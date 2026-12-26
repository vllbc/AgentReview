#import <AVFoundation/AVFoundation.h>
#import <AVKit/AVKit.h>
#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <CoreMedia/CoreMedia.h>
#import <QuartzCore/QuartzCore.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#import <ServiceManagement/ServiceManagement.h>
#import <Vision/Vision.h>
#import <Security/Security.h>
#import <signal.h>
#import <sys/file.h>
#import <sys/stat.h>
#import <sys/socket.h>
#import <sys/un.h>
#import <unistd.h>
#import <errno.h>
#import <CommonCrypto/CommonDigest.h>
#import "Client.h"
#import "Regions.h"
#import "VisualRegions.h"

// Keep the server warm, while keeping screenshots and credentials off the browser port.
// Each request has its own socket so a slow encode cannot stall the history window.
static BOOL arWriteAll(int fd, NSData *data) {
    const uint8_t *bytes = data.bytes;
    NSUInteger offset = 0;
    while (offset < data.length) {
        ssize_t n = send(fd, bytes + offset, data.length - offset, 0);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return NO;
        offset += n;
    }
    return YES;
}

static NSString *arHomeScopeTag(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *home = [env[@"AGENTREVIEW_HOME"] stringByExpandingTildeInPath] ?:
        [NSHomeDirectory() stringByAppendingPathComponent:@".agentreview"];
    NSString *resolved = [home stringByResolvingSymlinksInPath] ?: home;
    NSData *utf8 = [resolved dataUsingEncoding:NSUTF8StringEncoding];
    uint8_t digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(utf8.bytes, (CC_LONG)utf8.length, digest);
    NSMutableString *hex = [NSMutableString stringWithCapacity:16];
    for (int i = 0; i < 8; i++)
        [hex appendFormat:@"%02x", digest[i]];
    return hex;
}

static NSDictionary *arLocalRPC(NSData *body, NSInteger timeout, BOOL *transmitted) {
    *transmitted = NO;
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *home = [env[@"AGENTREVIEW_HOME"] stringByExpandingTildeInPath] ?:
        [NSHomeDirectory() stringByAppendingPathComponent:@".agentreview"];
    NSInteger port = [env[@"AGENTREVIEW_PORT"] integerValue];
    if (port <= 0 || port > 65535)
        port = 7823;
    NSString *pathFile = [home stringByAppendingPathComponent:
        [NSString stringWithFormat:@"service-%ld.path", (long)port]];
    NSString *path = [NSString stringWithContentsOfFile:pathFile encoding:NSUTF8StringEncoding error:nil];
    if (!path.isAbsolutePath)
        return nil;
    struct sockaddr_un addr = {0};
    addr.sun_family = AF_UNIX;
    addr.sun_len = sizeof(addr);
    if (![path getFileSystemRepresentation:addr.sun_path maxLength:sizeof(addr.sun_path)])
        return nil;
    struct stat st;
    if (lstat(path.stringByDeletingLastPathComponent.fileSystemRepresentation, &st) ||
        !S_ISDIR(st.st_mode) || st.st_uid != getuid() || (st.st_mode & 0077) ||
        lstat(addr.sun_path, &st) || !S_ISSOCK(st.st_mode) || st.st_uid != getuid())
        return nil;
    NSString *keyFile = [home stringByAppendingPathComponent:@"rpc.key"];
    if (lstat(keyFile.fileSystemRepresentation, &st) || !S_ISREG(st.st_mode) ||
        st.st_uid != getuid() || (st.st_mode & 0077) || st.st_size != 64)
        return nil;
    NSString *key = [NSString stringWithContentsOfFile:keyFile encoding:NSUTF8StringEncoding error:nil];
    if (key.length != 64 || [key rangeOfCharacterFromSet:
         [NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdef"].invertedSet].location != NSNotFound)
        return nil;
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0)
        return nil;
    @try {
        struct timeval limit = {.tv_sec = timeout};
        int on = 1;
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof(on));
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof(limit));
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit));
        uid_t uid;
        gid_t gid;
        if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) ||
            getpeereid(fd, &uid, &gid) || uid != getuid())
            return nil;
        NSString *headers = [NSString stringWithFormat:
            @"POST /api/client/rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
             "Content-Type: application/json\r\nX-Review: 1\r\nX-AgentReview-Key: %@\r\n"
             "Content-Length: %lu\r\n\r\n", key, (unsigned long)body.length];
        if (!arWriteAll(fd, [headers dataUsingEncoding:NSUTF8StringEncoding]) || !arWriteAll(fd, body))
            return nil;
        *transmitted = YES;
        NSMutableData *reply = [NSMutableData data];
        uint8_t buffer[16384];
        while (reply.length <= 32 * 1024 * 1024) {
            ssize_t n = recv(fd, buffer, sizeof(buffer), 0);
            if (n < 0 && errno == EINTR)
                continue;
            if (n < 0)
                return nil;
            if (!n)
                break;
            [reply appendBytes:buffer length:n];
        }
        if (reply.length < 16 || memcmp(reply.bytes, "HTTP/1.1 200 ", 13))
            return nil;
        NSRange cut = [reply rangeOfData:[@"\r\n\r\n" dataUsingEncoding:NSASCIIStringEncoding]
                                  options:0 range:NSMakeRange(0, MIN(reply.length, 16384))];
        if (cut.location == NSNotFound)
            return nil;
        NSData *json = [reply subdataWithRange:NSMakeRange(NSMaxRange(cut), reply.length - NSMaxRange(cut))];
        id result = [NSJSONSerialization JSONObjectWithData:json options:0 error:nil];
        return [result isKindOfClass:NSDictionary.class] ? result : nil;
    } @finally {
        close(fd);
    }
}

static id axAttr(AXUIElementRef element, CFStringRef key) {
    CFTypeRef value = NULL;
    if (element && AXUIElementCopyAttributeValue(element, key, &value) == kAXErrorSuccess)
        return CFBridgingRelease(value);
    return nil;
}

static BOOL axRect(AXUIElementRef element, NSRect *outRect) {
    if (!element || !outRect)
        return NO;
    id posObj = axAttr(element, kAXPositionAttribute);
    id sizeObj = axAttr(element, kAXSizeAttribute);
    if (!posObj || !sizeObj)
        return NO;
    CGPoint pt = CGPointZero;
    CGSize sz = CGSizeZero;
    if (!AXValueGetValue((__bridge AXValueRef)posObj, kAXValueTypeCGPoint, &pt) ||
        !AXValueGetValue((__bridge AXValueRef)sizeObj, kAXValueTypeCGSize, &sz))
        return NO;
    if (sz.width <= 0 || sz.height <= 0)
        return NO;
    *outRect = NSMakeRect(pt.x, pt.y, sz.width, sz.height);
    return YES;
}

static NSString *sanitizeURLString(id raw) {
    NSString *str = nil;
    if ([raw isKindOfClass:NSURL.class])
        str = [(NSURL *)raw absoluteString];
    else if ([raw isKindOfClass:NSString.class])
        str = (NSString *)raw;
    if (!str.length)
        return nil;
    NSURLComponents *c = [NSURLComponents componentsWithString:str];
    if (!c || (![c.scheme isEqualToString:@"http"] && ![c.scheme isEqualToString:@"https"]))
        return nil;
    c.user = nil;
    c.password = nil;
    c.query = nil;
    c.fragment = nil;
    return c.string;
}

static NSString *axFindURL(AXUIElementRef start) {
    id cur = (__bridge id)start;
    for (int hop = 0; hop < 18 && cur; hop++) {
        AXUIElementRef el = (__bridge AXUIElementRef)cur;
        NSString *u = sanitizeURLString(axAttr(el, CFSTR("AXURL")));
        if (u.length)
            return u;
        NSString *doc = sanitizeURLString(axAttr(el, kAXDocumentAttribute));
        if (doc.length)
            return doc;
        cur = axAttr(el, kAXParentAttribute);
    }
    return nil;
}

static BOOL isWebCapableBundle(NSString *bid) {
    if (!bid.length)
        return NO;
    for (NSString *prefix in @[
             @"com.brave.", @"com.google.Chrome", @"company.thebrowser.", @"com.microsoft.edgemac",
             @"com.apple.Safari", @"org.mozilla.firefox", @"com.microsoft.VSCode",
             @"com.todesktop.", @"com.figma.", @"app.zen-browser.", @"com.vivaldi."
         ]) {
        if ([bid hasPrefix:prefix])
            return YES;
    }
    return NO;
}

static BOOL isDockAllowedApp(NSRunningApplication *app) {
    if (!app || app.activationPolicy != NSApplicationActivationPolicyRegular)
        return NO;
    NSString *bid = app.bundleIdentifier;
    if (!bid.length)
        return NO;
    for (NSString *excluded in @[
             @"local.agentreview.desktop", @"com.apple.loginwindow", @"com.apple.Spotlight",
             @"com.apple.notificationcenterui", @"com.apple.controlcenter",
             @"com.apple.SystemUIServer", @"com.apple.ScreenSaver.Engine", @"com.apple.dock",
             @"com.apple.systempreferences", @"com.apple.finder",
             @"us.zoom.xos", @"org.videolan.vlc", @"com.colliderli.iina",
             @"com.apple.QuickTimePlayerX", @"com.apple.TV"
         ]) {
        if ([bid isEqualToString:excluded])
            return NO;
    }
    if (arIsAppDockHidden(bid))
        return NO;
    return YES;
}

static NSString *friendlyRole(NSString *role) {
    static NSDictionary *zhMap, *enMap;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      zhMap = @{
          @"AXButton" : @"按钮",
          @"AXLink" : @"链接",
          @"AXHeading" : @"标题",
          @"AXStaticText" : @"文字",
          @"AXTextField" : @"输入框",
          @"AXTextArea" : @"文本区",
          @"AXSecureTextField" : @"密码框",
          @"AXImage" : @"图片",
          @"AXCheckBox" : @"复选框",
          @"AXRadioButton" : @"单选框",
          @"AXPopUpButton" : @"下拉框",
          @"AXComboBox" : @"组合框",
          @"AXTabButton" : @"标签页",
          @"AXCell" : @"单元格",
          @"AXRow" : @"表格行",
          @"AXTable" : @"表格",
          @"AXList" : @"列表",
          @"AXGroup" : @"区块",
          @"AXToolbar" : @"工具栏",
          @"AXMenuButton" : @"菜单按钮",
      };
      enMap = @{
          @"AXButton" : @"Button",
          @"AXLink" : @"Link",
          @"AXHeading" : @"Heading",
          @"AXStaticText" : @"Text",
          @"AXTextField" : @"Text Field",
          @"AXTextArea" : @"Text Area",
          @"AXSecureTextField" : @"Password Field",
          @"AXImage" : @"Image",
          @"AXCheckBox" : @"Checkbox",
          @"AXRadioButton" : @"Radio Button",
          @"AXPopUpButton" : @"Dropdown",
          @"AXComboBox" : @"Combo Box",
          @"AXTabButton" : @"Tab",
          @"AXCell" : @"Cell",
          @"AXRow" : @"Row",
          @"AXTable" : @"Table",
          @"AXList" : @"List",
          @"AXGroup" : @"Section",
          @"AXToolbar" : @"Toolbar",
          @"AXMenuButton" : @"Menu Button",
      };
    });
    NSDictionary *map = arUseEnglish() ? enMap : zhMap;
    return map[role] ?: (role.length > 2 && [role hasPrefix:@"AX"] ? [role substringFromIndex:2]
                                                                  : (role ?: L(@"元素", @"Element")));
}

static BOOL isSensitiveRole(NSString *role) {
    return [role isEqualToString:@"AXTextField"] || [role isEqualToString:@"AXTextArea"] ||
           [role isEqualToString:@"AXSecureTextField"] || [role isEqualToString:@"AXComboBox"];
}

static NSString *axFindPageStatusText(AXUIElementRef root) {
    if (!root) return nil;
    NSRegularExpression *rx = [NSRegularExpression
        regularExpressionWithPattern:@"(?i)(?:page|slide|p\\.)\\s*\\d{1,4}\\s*(?:of|/)\\s*\\d{1,4}|第\\s*\\d{1,4}\\s*[页张]|(?:幻灯片|投影片)\\s*\\d{1,4}"
                             options:0
                               error:nil];
    if (!rx) return nil;
    NSMutableArray *queue = [NSMutableArray arrayWithObject:(__bridge id)root];
    NSMutableArray<NSNumber *> *depths = [NSMutableArray arrayWithObject:@0];
    NSUInteger visited = 0;
    while (queue.count && visited < 48) {
        id obj = queue.firstObject;
        NSInteger depth = depths.firstObject.integerValue;
        [queue removeObjectAtIndex:0];
        [depths removeObjectAtIndex:0];
        visited++;
        AXUIElementRef el = (__bridge AXUIElementRef)obj;
        for (NSString *attr in @[(__bridge NSString *)kAXTitleAttribute,
                                 (__bridge NSString *)kAXValueAttribute,
                                 (__bridge NSString *)kAXDescriptionAttribute]) {
            id v = axAttr(el, (__bridge CFStringRef)attr);
            if ([v isKindOfClass:NSString.class]) {
                NSString *s = (NSString *)v;
                if (s.length > 0 && s.length <= 160 &&
                    [rx firstMatchInString:s options:0 range:NSMakeRange(0, s.length)]) {
                    return s;
                }
            }
        }
        if (depth >= 4) continue;
        NSArray *children = axAttr(el, kAXChildrenAttribute);
        if ([children isKindOfClass:NSArray.class]) {
            NSUInteger limit = MIN(children.count, (NSUInteger)12);
            for (NSUInteger i = 0; i < limit; i++) {
                [queue addObject:children[i]];
                [depths addObject:@(depth + 1)];
            }
        }
    }
    return nil;
}

static NSMutableDictionary *contextForApp(NSRunningApplication *targetApp) {
    NSRunningApplication *front = targetApp ?: NSWorkspace.sharedWorkspace.frontmostApplication;
    NSMutableDictionary *info =
        [@{@"application" : front.localizedName ?: @""} mutableCopy];
    if (front.bundleIdentifier.length)
        info[@"bundle_id"] = front.bundleIdentifier;
    if (AXIsProcessTrusted() && front) {
        AXUIElementRef app = AXUIElementCreateApplication(front.processIdentifier);
        id win = axAttr(app, kAXFocusedWindowAttribute);
        if (win) {
            AXUIElementRef winEl = (__bridge AXUIElementRef)win;
            NSString *title = axAttr(winEl, kAXTitleAttribute);
            NSString *doc = axAttr(winEl, kAXDocumentAttribute);
            if ([title isKindOfClass:NSString.class] && title.length)
                info[@"window"] = title;
            if ([doc isKindOfClass:NSString.class]) {
                if ([doc hasPrefix:@"file:///"]) {
                    NSString *p = [NSURL URLWithString:doc].path;
                    if (p.isAbsolutePath)
                        info[@"document"] = p;
                } else {
                    NSString *u = sanitizeURLString(doc);
                    if (u.length)
                        info[@"url"] = u;
                    else if (doc.isAbsolutePath)
                        info[@"document"] = doc;
                }
            }
            if (!info[@"url"]) {
                NSString *u = axFindURL(winEl);
                if (u.length)
                    info[@"url"] = u;
            }
            NSString *pageText = axFindPageStatusText(winEl);
            if (pageText.length)
                info[@"native_page_text"] = pageText;
        }
        CFRelease(app);
    }
    return info;
}

static NSString *ocrTextForImage(NSImage *img) {
    if (!img)
        return nil;
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg)
        return nil;
    __block NSMutableArray<NSString *> *lines = [NSMutableArray array];
    VNRecognizeTextRequest *req = [[VNRecognizeTextRequest alloc]
        initWithCompletionHandler:^(VNRequest *request, NSError *error) {
          if (error)
              return;
          for (VNRecognizedTextObservation *obs in request.results) {
              VNRecognizedText *top = [obs topCandidates:1].firstObject;
              if (top.string.length) {
                  NSString *clean = [top.string
                      stringByTrimmingCharactersInSet:NSCharacterSet
                                                          .whitespaceAndNewlineCharacterSet];
                  if (clean.length)
                      [lines addObject:clean];
              }
              if (lines.count >= 14)
                  break;
          }
        }];
    // Only the selected crop reaches this background path. Fast mode misses
    // Chinese headings and table cells even with zh-Hans requested.
    req.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
    req.usesLanguageCorrection = NO;
    req.recognitionLanguages = @[ @"zh-Hans", @"en-US", @"zh-Hant" ];
    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:cg options:@{}];
    [handler performRequests:@[ req ] error:nil];
    if (!lines.count)
        return nil;
    NSString *joined = [lines componentsJoinedByString:@" | "];
    return joined.length > 420 ? [joined substringToIndex:420] : joined;
}

static NSDictionary *describeAXElement(AXUIElementRef el, NSRect r, NSArray<NSString *> *ancestors) {
    NSString *role = axAttr(el, kAXRoleAttribute);
    if (![role isKindOfClass:NSString.class])
        role = @"";
    if ([role isEqualToString:@"AXWindow"] || [role isEqualToString:@"AXScrollArea"] ||
        [role isEqualToString:@"AXWebArea"])
        return nil;

    NSString *subrole = axAttr(el, kAXSubroleAttribute);
    NSString *title = axAttr(el, kAXTitleAttribute);
    NSString *desc = axAttr(el, kAXDescriptionAttribute);
    id rawVal = isSensitiveRole(role) ? nil : axAttr(el, kAXValueAttribute);
    NSString *valStr = [rawVal isKindOfClass:NSString.class] ? (NSString *)rawVal : nil;
    NSString *domId = axAttr(el, CFSTR("AXDOMIdentifier"));
    NSArray *domClasses = axAttr(el, CFSTR("AXDOMClassList"));
    NSString *url = axFindURL(el);

    NSMutableDictionary *meta = [NSMutableDictionary dictionary];
    if (role.length)
        meta[@"role"] = role;
    if ([subrole isKindOfClass:NSString.class] && subrole.length)
        meta[@"subrole"] = subrole;
    if ([title isKindOfClass:NSString.class] && title.length)
        meta[@"title"] = title.length > 140 ? [title substringToIndex:140] : title;
    if ([desc isKindOfClass:NSString.class] && desc.length)
        meta[@"description"] = desc.length > 140 ? [desc substringToIndex:140] : desc;
    if (valStr.length) {
        NSString *trimmed =
            [valStr stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (trimmed.length)
            meta[@"text"] = trimmed.length > 180 ? [trimmed substringToIndex:180] : trimmed;
    }
    if ([domId isKindOfClass:NSString.class] && domId.length)
        meta[@"dom_id"] = domId;
    if ([domClasses isKindOfClass:NSArray.class] && domClasses.count) {
        NSMutableArray *clean = [NSMutableArray array];
        for (id c in domClasses) {
            if ([c isKindOfClass:NSString.class] && [c length] && clean.count < 8)
                [clean addObject:c];
        }
        if (clean.count)
            meta[@"dom_classes"] = clean;
    }
    if (ancestors.count)
        meta[@"ancestor_path"] = ancestors;

    NSString *shortText = meta[@"title"] ?: meta[@"text"] ?: meta[@"description"] ?: @"";
    if (shortText.length > 22)
        shortText = [[shortText substringToIndex:22] stringByAppendingString:@"…"];
    NSString *label = friendlyRole(role);
    if (meta[@"dom_id"])
        label = [NSString stringWithFormat:@"%@ #%@", label, meta[@"dom_id"]];
    else if (shortText.length)
        label = [NSString stringWithFormat:@"%@ · %@", label, shortText];

    NSMutableDictionary *out = [@{
        @"rect" : [NSValue valueWithRect:r],
        @"label" : label,
        @"meta" : meta,
    } mutableCopy];
    if (url.length)
        out[@"url"] = url;
    return out;
}

static NSArray<NSDictionary *> *inspectElementChainAt(AXUIElementRef appRef, NSPoint quartzPt,
                                                      NSRect winQuartz) {
    if (!appRef)
        return nil;
    AXUIElementRef hit = NULL;
    if (AXUIElementCopyElementAtPosition(appRef, (float)quartzPt.x, (float)quartzPt.y, &hit) !=
            kAXErrorSuccess ||
        !hit)
        return nil;
    id cur = CFBridgingRelease(hit);
    NSMutableArray *rawNodes = [NSMutableArray array];
    NSMutableArray<NSValue *> *rawRects = [NSMutableArray array];
    NSMutableArray<NSString *> *rawSegs = [NSMutableArray array];
    CGFloat winArea = NSIsEmptyRect(winQuartz) ? 0 : (winQuartz.size.width * winQuartz.size.height);

    for (int hop = 0; hop < 10 && cur && rawNodes.count < 6; hop++) {
        AXUIElementRef el = (__bridge AXUIElementRef)cur;
        NSRect r = NSZeroRect;
        if (axRect(el, &r) && r.size.width >= 6 && r.size.height >= 6) {
            NSString *role = axAttr(el, kAXRoleAttribute);
            BOOL skipRole = [role isEqualToString:@"AXWindow"] ||
                            [role isEqualToString:@"AXScrollArea"] ||
                            [role isEqualToString:@"AXWebArea"];
            BOOL tooBig = (winArea > 0 && (r.size.width * r.size.height) > winArea * 0.85);
            if (!skipRole && !tooBig) {
                BOOL dup = NO;
                if (rawRects.count) {
                    NSRect prev = [rawRects.lastObject rectValue];
                    if (fabs(prev.origin.x - r.origin.x) < 2 && fabs(prev.origin.y - r.origin.y) < 2 &&
                        fabs(prev.size.width - r.size.width) < 2 &&
                        fabs(prev.size.height - r.size.height) < 2)
                        dup = YES;
                }
                if (!dup) {
                    // Cache breadcrumb segment ONCE per node (eliminates O(N^2) redundant AX IPCs)
                    NSString *at = axAttr(el, kAXTitleAttribute);
                    NSString *ad = axAttr(el, CFSTR("AXDOMIdentifier"));
                    NSString *seg = friendlyRole([role isKindOfClass:NSString.class] ? role : @"");
                    if ([ad isKindOfClass:NSString.class] && ad.length)
                        seg = [NSString stringWithFormat:@"%@#%@", seg, ad];
                    else if ([at isKindOfClass:NSString.class] && at.length)
                        seg = [NSString stringWithFormat:@"%@(%@)", seg,
                                                         at.length > 24 ? [at substringToIndex:24] : at];
                    [rawNodes addObject:cur];
                    [rawRects addObject:[NSValue valueWithRect:r]];
                    [rawSegs addObject:seg];
                }
            }
        }
        cur = axAttr(el, kAXParentAttribute);
    }
    if (!rawNodes.count)
        return nil;

    NSMutableArray<NSDictionary *> *chain = [NSMutableArray array];
    for (NSUInteger i = 0; i < rawNodes.count; i++) {
        NSMutableArray<NSString *> *ancestors = [NSMutableArray array];
        for (NSInteger j = (NSInteger)rawNodes.count - 1; j > (NSInteger)i; j--)
            [ancestors addObject:rawSegs[j]];
        NSDictionary *desc =
            describeAXElement((__bridge AXUIElementRef)rawNodes[i], [rawRects[i] rectValue], ancestors);
        if (desc)
            [chain addObject:desc];
    }
    return chain.count ? chain : nil;
}

static NSRect region(NSPoint a, NSPoint b, CGFloat top) {
    return NSIntegralRect(
        NSMakeRect(MIN(a.x, b.x), top - MAX(a.y, b.y), fabs(a.x - b.x), fabs(a.y - b.y)));
}

static NSString *formatDurationSec(NSInteger sec) {
    if (sec < 0)
        sec = 0;
    return [NSString stringWithFormat:@"%02ld:%02ld", (long)(sec / 60), (long)(sec % 60)];
}

@interface SelectionPanel : NSPanel
@end
@implementation SelectionPanel
- (BOOL)canBecomeKeyWindow {
    return YES;
}
@end

static const NSModalResponse ARComposeCopyMarkdown = 1005;

@interface ComposePanel : NSPanel
@property(copy) void (^onSelectTool)(NSInteger toolIndex);
@property(copy) void (^onCopyImage)(void);
@property(copy) BOOL (^onUndoMarkup)(void);
@property(copy) BOOL (^onRedoMarkup)(void);
@property(copy) BOOL (^onCancelOverride)(void);
@property(copy) void (^onZoomStep)(NSInteger delta);
@end
@implementation ComposePanel
- (BOOL)canBecomeKeyWindow {
    return YES;
}
- (void)cancelOperation:(id)sender {
    if (self.onCancelOverride && self.onCancelOverride())
        return;
    [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
}
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    NSEventModifierFlags mods = event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    NSString *key = event.charactersIgnoringModifiers.lowercaseString;
    BOOL imeActive = [self.firstResponder isKindOfClass:NSTextView.class] &&
                     [(NSTextView *)self.firstResponder hasMarkedText];
    if (imeActive && (event.keyCode == kVK_Escape || event.keyCode == kVK_Return || event.keyCode == kVK_ANSI_KeypadEnter))
        return NO;
    if (event.keyCode==kVK_Escape && self.onCancelOverride && self.onCancelOverride()) return YES;
    if (mods == NSEventModifierFlagCommand) {
        if ((event.keyCode == kVK_Return || event.keyCode == kVK_ANSI_KeypadEnter) && !imeActive) {
            [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
            return YES;
        }
        if ([key isEqual:@"w"]) {
            [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
            return YES;
        }
        if ([key isEqual:@"z"] && self.onUndoMarkup && self.onUndoMarkup())
            return YES;
        if (self.onZoomStep) {
            if ([key isEqual:@"="] || [key isEqual:@"+"] ||
                event.keyCode == kVK_ANSI_Equal || event.keyCode == kVK_ANSI_KeypadPlus) {
                self.onZoomStep(1);
                return YES;
            }
            if ([key isEqual:@"-"] || event.keyCode == kVK_ANSI_Minus ||
                event.keyCode == kVK_ANSI_KeypadMinus) {
                self.onZoomStep(-1);
                return YES;
            }
            if ([key isEqual:@"0"] || event.keyCode == kVK_ANSI_0 ||
                event.keyCode == kVK_ANSI_Keypad0) {
                self.onZoomStep(0);
                return YES;
            }
        }
        if (self.onSelectTool && key.length == 1) {
            unichar ch = [key characterAtIndex:0];
            if (ch >= '1' && ch <= '7') {
                self.onSelectTool((NSInteger)(ch - '1'));
                return YES;
            }
        }
        NSString *action = @{
            @"a" : @"selectAll:",
            @"v" : @"paste:",
            @"c" : @"copy:",
            @"x" : @"cut:",
            @"z" : @"undo:"
        }[key];
        if (action && [NSApp sendAction:NSSelectorFromString(action) to:self.firstResponder from:self])
            return YES;
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) &&
               self.onZoomStep &&
               ([key isEqual:@"="] || [key isEqual:@"+"] ||
                event.keyCode == kVK_ANSI_Equal || event.keyCode == kVK_ANSI_KeypadPlus)) {
        self.onZoomStep(1);
        return YES;
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqual:@"c"]) {
        if (self.onCopyImage) {
            self.onCopyImage();
            return YES;
        }
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqual:@"z"]) {
        if (self.onRedoMarkup && self.onRedoMarkup())
            return YES;
        if ([NSApp sendAction:@selector(redo:) to:self.firstResponder from:self])
            return YES;
    } else if (mods == NSEventModifierFlagOption && !imeActive &&
               (event.keyCode == kVK_Return || event.keyCode == kVK_ANSI_KeypadEnter)) {
        [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
        return YES;
    }
    return [super performKeyEquivalent:event];
}
@end

#import "Practice.h"

@interface VerifyPanel : NSPanel
@property(copy) void (^onNavigate)(NSInteger delta);
@property(copy) BOOL (^onAccept)(void);
@end
@implementation VerifyPanel
- (BOOL)canBecomeKeyWindow {
    return YES;
}
- (void)cancelOperation:(id)sender {
    [self orderOut:nil];
}
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    NSEventModifierFlags mods = event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    NSString *key = event.charactersIgnoringModifiers.lowercaseString;
    BOOL imeActive = [self.firstResponder isKindOfClass:NSTextView.class] &&
                     [(NSTextView *)self.firstResponder hasMarkedText];
    if (mods == NSEventModifierFlagCommand && !imeActive &&
        (event.keyCode == kVK_Return || event.keyCode == kVK_ANSI_KeypadEnter) &&
        self.onAccept && self.onAccept()) {
        return YES;
    }
    if (mods == NSEventModifierFlagCommand && [key isEqual:@"w"]) {
        [self orderOut:nil];
        return YES;
    }
    if (mods == NSEventModifierFlagCommand && self.onNavigate) {
        if ([key isEqual:@"["]) {
            self.onNavigate(-1);
            return YES;
        }
        if ([key isEqual:@"]"]) {
            self.onNavigate(1);
            return YES;
        }
    }
    if (event.keyCode == kVK_Escape && mods == 0) {
        BOOL imeActive = [self.firstResponder isKindOfClass:NSTextView.class] &&
                         [(NSTextView *)self.firstResponder hasMarkedText];
        if (!imeActive) {
            [self orderOut:nil];
            return YES;
        }
    }
    return [super performKeyEquivalent:event];
}
@end

@interface DockPanel : NSPanel
@end
@implementation DockPanel
- (BOOL)canBecomeKeyWindow {
    return NO;
}
- (BOOL)canBecomeMainWindow {
    return NO;
}
@end

// Store relative position on the chosen display, independent of queue width.
static NSString *const DockPlacement = @"AR.dockPlacement.v1";
static NSPoint dockPosition(NSRect visible, NSSize size, CGFloat x, CGFloat y) {
    return NSMakePoint(
        NSMinX(visible) + 12 + MAX(0, visible.size.width - size.width - 24) * MIN(1, MAX(0, x)),
        NSMinY(visible) + 12 + MAX(0, visible.size.height - size.height - 24) * MIN(1, MAX(0, y)));
}
@interface DockGrip : NSView
@property BOOL dragging;
@property NSPoint offset;
@end
@implementation DockGrip
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return YES;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (void)resetCursorRects {
    [self addCursorRect:self.bounds cursor:NSCursor.openHandCursor];
}
- (void)drawRect:(NSRect)dirty {
    [[NSColor colorWithWhite:1 alpha:0.62] setFill];
    for (int i = 0; i < 2; i++)
        for (int j = 0; j < 3; j++)
            [[NSBezierPath bezierPathWithOvalInRect:NSMakeRect(10 + 5 * i, 13 + 5 * j, 2.5, 2.5)] fill];
}
- (void)mouseDown:(NSEvent *)e {
    self.offset = e.locationInWindow;
    self.dragging = YES;
    [NSCursor.closedHandCursor push];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!self.dragging)
        return;
    NSPoint pt = [self.window convertPointToScreen:e.locationInWindow];
    [self.window setFrameOrigin:NSMakePoint(pt.x - self.offset.x, pt.y - self.offset.y)];
}
- (void)mouseUp:(NSEvent *)e {
    if (!self.dragging)
        return;
    self.dragging = NO;
    [NSCursor pop];
    NSScreen *screen = self.window.screen ?: NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    if (!screen)
        return;
    NSNumber *dispNum = screen.deviceDescription[@"NSScreenNumber"];
    NSRect v = screen.visibleFrame, f = self.window.frame;
    CGFloat x = (NSMinX(f) - NSMinX(v) - 12) / MAX(1, v.size.width - f.size.width - 24);
    CGFloat y = (NSMinY(f) - NSMinY(v) - 12) / MAX(1, v.size.height - f.size.height - 24);
    if (dispNum) {
        [NSUserDefaults.standardUserDefaults
            setObject:@{@"display" : dispNum, @"x" : @(x), @"y" : @(y)}
               forKey:DockPlacement];
    }
    [self.window setFrameOrigin:dockPosition(v, f.size, x, y)];
}
@end

@interface ARDockCapsuleView : NSView
@property BOOL recordingGlow;
@property BOOL reviewMode;
@property BOOL revisionHighlight;
@property CGFloat topDividerY;
@property CGFloat permDividerY;
@end
@implementation ARDockCapsuleView
- (void)drawRect:(NSRect)dirtyRect {
    NSRect b = NSInsetRect(self.bounds, 0.5, 0.5);
    CGFloat r = MIN(19.0, b.size.height * 0.5);
    NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:b xRadius:r yRadius:r];
    NSGradient *grad = [[NSGradient alloc]
        initWithStartingColor:[NSColor colorWithRed:0.118 green:0.133 blue:0.173 alpha:0.96]
                  endingColor:[NSColor colorWithRed:0.075 green:0.086 blue:0.114 alpha:0.97]];
    [grad drawInBezierPath:bp angle:-90.0];

    // Subtle inner top specular rim & row dividers
    [NSGraphicsContext saveGraphicsState];
    [bp addClip];
    NSBezierPath *sheen = [NSBezierPath bezierPath];
    sheen.lineWidth = 1.0;
    [sheen moveToPoint:NSMakePoint(r * 0.85, NSMaxY(b) - 0.5)];
    [sheen lineToPoint:NSMakePoint(NSMaxX(b) - r * 0.85, NSMaxY(b) - 0.5)];
    [[NSColor colorWithWhite:1.0 alpha:0.18] setStroke];
    [sheen stroke];
    if (self.topDividerY > 1.0) {
        NSBezierPath *div = [NSBezierPath bezierPath];
        div.lineWidth = 0.8;
        [div moveToPoint:NSMakePoint(10.0, self.topDividerY)];
        [div lineToPoint:NSMakePoint(NSMaxX(b) - 10.0, self.topDividerY)];
        [[NSColor colorWithWhite:1.0 alpha:0.11] setStroke];
        [div stroke];
    }
    if (self.permDividerY > 1.0) {
        NSRect permBand = NSMakeRect(0, self.topDividerY, NSWidth(self.bounds), self.permDividerY - self.topDividerY);
        [[NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:0.11] setFill];
        NSRectFillUsingOperation(permBand, NSCompositingOperationSourceOver);
        NSBezierPath *pdiv = [NSBezierPath bezierPath];
        pdiv.lineWidth = 0.8;
        [pdiv moveToPoint:NSMakePoint(10.0, self.permDividerY)];
        [pdiv lineToPoint:NSMakePoint(NSMaxX(b) - 10.0, self.permDividerY)];
        [[NSColor colorWithRed:0.988 green:0.827 blue:0.302 alpha:0.22] setStroke];
        [pdiv stroke];
    }
    [NSGraphicsContext restoreGraphicsState];

    bp.lineWidth = 1.0;
    // Neutral translucent obsidian rim (avoid neon colored perimeter strokes)
    NSColor *strokeCol = [NSColor colorWithWhite:1.0 alpha:0.16];
    [strokeCol setStroke];
    [bp stroke];
}
@end

@interface DockPillButton : NSButton
@property(strong) NSColor *fillColor;
@property(strong) NSColor *hoverColor;
@property(strong) NSColor *borderColor;
@property(strong) NSColor *textColor;
@property(copy) NSString *pillTitle;
@property(copy) NSString *symbolName;
@property(strong) NSColor *symbolColor;
@property BOOL symbolTrailing;
@property BOOL isMonospace;
@property BOOL hovered;
- (CGFloat)fittingWidth;
@end
@implementation DockPillButton
- (void)updateTrackingAreas {
    [super updateTrackingAreas];
    for (NSTrackingArea *ta in self.trackingAreas)
        [self removeTrackingArea:ta];
    NSTrackingArea *area = [[NSTrackingArea alloc]
        initWithRect:self.bounds
             options:NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways |
                     NSTrackingInVisibleRect
               owner:self
            userInfo:nil];
    [self addTrackingArea:area];
}
- (void)mouseEntered:(NSEvent *)event {
    self.hovered = YES;
    [self setNeedsDisplay:YES];
}
- (void)mouseExited:(NSEvent *)event {
    self.hovered = NO;
    [self setNeedsDisplay:YES];
}
- (NSImage *)configuredSymbolImageForText:(BOOL)hasText {
    if (!self.symbolName.length)
        return nil;
    CGFloat pt = self.symbolTrailing ? 9.0 : (hasText ? 11.5 : 10.5);
    NSImageSymbolConfiguration *cfg =
        [NSImageSymbolConfiguration configurationWithPointSize:pt
                                                        weight:NSFontWeightSemibold];
    return [[NSImage imageWithSystemSymbolName:self.symbolName
                      accessibilityDescription:nil] imageWithSymbolConfiguration:cfg];
}
- (CGFloat)fittingWidth {
    NSString *text = self.pillTitle ?: @"";
    NSFont *font = self.isMonospace
                       ? [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightSemibold]
                       : [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat textW = text.length ? ceil([text sizeWithAttributes:@{NSFontAttributeName : font}].width) : 0.0;
    NSImage *raw = [self configuredSymbolImageForText:text.length > 0];
    CGFloat iconW = raw ? ceil(raw.size.width) : 0.0;
    CGFloat padX = text.length ? 9.0 : 5.0;
    CGFloat gap = (iconW > 0.0 && text.length) ? 4.5 : 0.0;
    return ceil(padX * 2.0 + iconW + gap + textW + 6.0);
}
- (void)drawRect:(NSRect)dirtyRect {
    BOOL pressed = self.enabled && self.highlighted;
    NSColor *bg = pressed ? [NSColor colorWithWhite:1.0 alpha:0.24]
                          : (self.hovered ? (self.hoverColor ?: self.fillColor) : self.fillColor);
    if (pressed && self.fillColor && self.fillColor.alphaComponent > 0.5)
        bg = [self.hoverColor ?: self.fillColor blendedColorWithFraction:0.18 ofColor:NSColor.blackColor];
    NSRect pillR = NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:pillR xRadius:12.5 yRadius:12.5];
    if ((bg && bg.alphaComponent > 0.001) || self.borderColor) {
        if (bg && bg.alphaComponent > 0.001) {
            [bg setFill];
            [bp fill];
        }
        NSColor *bd = (self.hovered || pressed) ? [NSColor colorWithWhite:1.0 alpha:0.26] : self.borderColor;
        if (bd) {
            [bd setStroke];
            bp.lineWidth = 0.85;
            [bp stroke];
        }
    }
    [NSGraphicsContext saveGraphicsState];
    [bp addClip];
    NSString *text = self.pillTitle ?: @"";
    NSColor *fg = self.textColor ?: NSColor.whiteColor;
    NSFont *font = self.isMonospace
                       ? [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightSemibold]
                       : [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
    ps.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *attrs = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : fg,
        NSParagraphStyleAttributeName : ps,
    };
    NSSize sz = text.length ? [text sizeWithAttributes:attrs] : NSZeroSize;

    NSImage *iconImg = nil;
    NSImage *raw = [self configuredSymbolImageForText:text.length > 0];
    if (raw) {
        iconImg = [raw copy];
        [iconImg lockFocus];
        [(self.symbolColor ?: fg) set];
        NSRectFillUsingOperation(NSMakeRect(0, 0, iconImg.size.width, iconImg.size.height),
                                 NSCompositingOperationSourceAtop);
        [iconImg unlockFocus];
    }
    CGFloat pressY = pressed ? -0.5 : 0.0;
    CGFloat padX = text.length ? 9.0 : 0.0;
    CGFloat gap = (iconImg && text.length) ? 4.5 : 0.0;
    CGFloat iconW = iconImg ? iconImg.size.width : 0.0;
    CGFloat maxTextW = MAX(0.0, self.bounds.size.width - padX * 2.0 - iconW - gap);
    CGFloat drawTextW = MIN(ceil(sz.width), maxTextW);
    CGFloat totalW = iconW + gap + drawTextW;
    CGFloat x = MAX(padX, floor((self.bounds.size.width - totalW) * 0.5));
    if (self.symbolTrailing) {
        if (text.length && drawTextW > 1.0) {
            CGFloat ty = floor((self.bounds.size.height - sz.height) * 0.5) - 0.5 + pressY;
            [text drawInRect:NSMakeRect(x, ty, drawTextW + 1.0, sz.height + 2.0) withAttributes:attrs];
            x += drawTextW + gap;
        }
        if (iconImg) {
            CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5) + pressY;
            [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                       fromRect:NSZeroRect
                      operation:NSCompositingOperationSourceOver
                       fraction:1.0
                 respectFlipped:YES
                          hints:nil];
        }
    } else {
        if (iconImg) {
            CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5) + pressY;
            [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                       fromRect:NSZeroRect
                      operation:NSCompositingOperationSourceOver
                       fraction:1.0
                 respectFlipped:YES
                          hints:nil];
            x += iconW + gap;
        }
        if (text.length && drawTextW > 1.0) {
            CGFloat ty = floor((self.bounds.size.height - sz.height) * 0.5) - 0.5 + pressY;
            [text drawInRect:NSMakeRect(x, ty, drawTextW + 1.0, sz.height + 2.0) withAttributes:attrs];
        }
    }
    [NSGraphicsContext restoreGraphicsState];
}
@end

static NSImage *statusIcon(void) {
    NSImage *img = [NSImage imageWithSize:NSMakeSize(17, 17)
                                  flipped:NO
                           drawingHandler:^BOOL(NSRect r) {
                             [NSColor.blackColor setStroke];
                             [NSColor.blackColor setFill];
                             NSBezierPath *doc =
                                 [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(2.5, 2.0, 12.0, 13.0)
                                                                 xRadius:2.4
                                                                 yRadius:2.4];
                             doc.lineWidth = 1.45;
                             [doc stroke];
                             NSBezierPath *lines = [NSBezierPath bezierPath];
                             lines.lineWidth = 1.3;
                             lines.lineCapStyle = NSLineCapStyleRound;
                             [lines moveToPoint:NSMakePoint(5.4, 11.1)];
                             [lines lineToPoint:NSMakePoint(11.6, 11.1)];
                             [lines moveToPoint:NSMakePoint(5.4, 8.2)];
                             [lines lineToPoint:NSMakePoint(9.2, 8.2)];
                             [lines stroke];
                             NSBezierPath *dot =
                                 [NSBezierPath bezierPathWithOvalInRect:NSMakeRect(9.4, 4.1, 3.2, 3.2)];
                             [dot fill];
                             return YES;
                           }];
    img.template = YES;
    return img;
}

@interface Shade : NSView {
    CGImageRef _backdropCG;
}
@property(strong) NSImage *backdrop;
@property(nonatomic) CGImageRef backdropCG;
@property NSRect hole;
@property NSRect hoverRect;
@property NSPoint cursorLocal;
@property BOOL showLoupe;
@property(copy) NSString *cursorHex;
@property(strong) NSColor *cursorColor;
@property(copy) NSString *hudToast;
@property(copy) NSString *hoverLabel;
@property(copy) NSString *hintText;
- (void)updateSampleAtLocalPoint:(NSPoint)pt;
@end
@implementation Shade
- (void)dealloc {
    if (_backdropCG) {
        CGImageRelease(_backdropCG);
        _backdropCG = NULL;
    }
}
- (CGImageRef)backdropCG {
    if (!_backdropCG && self.backdrop) {
        CGImageRef cg = [self.backdrop CGImageForProposedRect:NULL context:nil hints:nil];
        if (cg)
            _backdropCG = CGImageRetain(cg);
    }
    return _backdropCG;
}
- (void)setBackdropCG:(CGImageRef)cg {
    if (_backdropCG == cg)
        return;
    if (_backdropCG)
        CGImageRelease(_backdropCG);
    _backdropCG = cg ? CGImageRetain(cg) : NULL;
}
- (void)updateSampleAtLocalPoint:(NSPoint)pt {
    self.cursorLocal = pt;
    CGImageRef cg = self.backdropCG;
    if (!cg || self.bounds.size.width <= 0 || self.bounds.size.height <= 0)
        return;
    size_t pw = CGImageGetWidth(cg), ph = CGImageGetHeight(cg);
    if (!pw || !ph)
        return;
    NSInteger px = (NSInteger)llround(pt.x / self.bounds.size.width * (CGFloat)pw);
    NSInteger py = (NSInteger)llround((1.0 - pt.y / self.bounds.size.height) * (CGFloat)ph);
    px = MAX(0, MIN(px, (NSInteger)pw - 1));
    py = MAX(0, MIN(py, (NSInteger)ph - 1));
    // 1x1 direct pixel read (0.03 ms, 4 bytes vs 180 ms + 36 MB full-screen bitmap copy!)
    CGImageRef pxImg = CGImageCreateWithImageInRect(cg, CGRectMake(px, py, 1, 1));
    if (!pxImg)
        return;
    uint8_t rgba[4] = {0, 0, 0, 255};
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef ctx = CGBitmapContextCreate(rgba, 1, 1, 8, 4, cs,
                                             kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
    if (ctx) {
        CGContextDrawImage(ctx, CGRectMake(0, 0, 1, 1), pxImg);
        CGContextRelease(ctx);
    }
    if (cs)
        CGColorSpaceRelease(cs);
    CGImageRelease(pxImg);
    self.cursorColor = [NSColor colorWithSRGBRed:rgba[0] / 255.0
                                           green:rgba[1] / 255.0
                                            blue:rgba[2] / 255.0
                                           alpha:1.0];
    self.cursorHex = [NSString stringWithFormat:@"#%02X%02X%02X", rgba[0], rgba[1], rgba[2]];
}
- (void)drawLoupeIfNeeded {
    CGImageRef cg = self.backdropCG;
    if (!self.showLoupe || !cg || self.bounds.size.width <= 0 || self.bounds.size.height <= 0)
        return;
    CGFloat sz = 104, footerH = 24, totalH = sz + footerH;
    CGFloat lx = self.cursorLocal.x + 22;
    CGFloat ly = self.cursorLocal.y - totalH - 18;
    if (lx + sz > self.bounds.size.width - 12)
        lx = self.cursorLocal.x - sz - 22;
    if (ly < 12)
        ly = self.cursorLocal.y + 22;
    if (ly + totalH > self.bounds.size.height - 12)
        ly = self.bounds.size.height - totalH - 12;

    NSRect card = NSMakeRect(floor(lx), floor(ly), sz, totalH);
    NSRect imgRect = NSMakeRect(card.origin.x, card.origin.y + footerH, sz, sz);
    NSBezierPath *clip = [NSBezierPath bezierPathWithRoundedRect:card xRadius:11 yRadius:11];
    [NSGraphicsContext saveGraphicsState];
    [clip addClip];
    [[NSColor colorWithRed:0.09 green:0.09 blue:0.11 alpha:0.94] setFill];
    NSRectFill(card);

    CGFloat samplePts = 18.0; // ~6x zoom
    CGFloat pw = (CGFloat)CGImageGetWidth(cg), ph = (CGFloat)CGImageGetHeight(cg);
    CGFloat rawSx = (self.cursorLocal.x - samplePts * 0.5) / self.bounds.size.width * pw;
    CGFloat rawSy = (1.0 - (self.cursorLocal.y + samplePts * 0.5) / self.bounds.size.height) * ph;
    CGFloat rawSw = samplePts / self.bounds.size.width * pw;
    CGFloat rawSh = samplePts / self.bounds.size.height * ph;
    CGRect cropR = CGRectIntersection(CGRectIntegral(CGRectMake(rawSx, rawSy, rawSw, rawSh)),
                                      CGRectMake(0, 0, pw, ph));
    if (!CGRectIsEmpty(cropR) && rawSw > 0 && rawSh > 0) {
        CGImageRef sub = CGImageCreateWithImageInRect(cg, cropR);
        if (sub) {
            CGContextRef gctx = NSGraphicsContext.currentContext.CGContext;
            CGContextSetInterpolationQuality(gctx, kCGInterpolationNone);
            CGFloat dx = imgRect.origin.x + (cropR.origin.x - rawSx) / rawSw * imgRect.size.width;
            CGFloat dw = cropR.size.width / rawSw * imgRect.size.width;
            CGFloat dh = cropR.size.height / rawSh * imgRect.size.height;
            CGFloat dy = NSMaxY(imgRect) - (cropR.origin.y - rawSy + cropR.size.height) / rawSh * imgRect.size.height;
            CGContextDrawImage(gctx, CGRectMake(dx, dy, dw, dh), sub);
            CGImageRelease(sub);
        }
    }

    // Crosshair reticle at exact center pixel
    CGFloat cx = NSMidX(imgRect), cy = NSMidY(imgRect);
    [[NSColor colorWithWhite:1 alpha:0.8] setStroke];
    NSBezierPath *cross = [NSBezierPath bezierPath];
    cross.lineWidth = 1.0;
    [cross moveToPoint:NSMakePoint(imgRect.origin.x, cy)];
    [cross lineToPoint:NSMakePoint(NSMaxX(imgRect), cy)];
    [cross moveToPoint:NSMakePoint(cx, imgRect.origin.y)];
    [cross lineToPoint:NSMakePoint(cx, NSMaxY(imgRect))];
    [cross stroke];
    NSRect centerPx = NSMakeRect(cx - 3.5, cy - 3.5, 7, 7);
    [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0] setStroke];
    [NSBezierPath strokeRect:centerPx];

    // Footer color swatch + HEX
    if (self.cursorColor) {
        [self.cursorColor setFill];
        [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(card.origin.x + 8, card.origin.y + 6, 12, 12)
                                         xRadius:3
                                         yRadius:3] fill];
        [[NSColor colorWithWhite:1 alpha:0.35] setStroke];
        [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(card.origin.x + 8, card.origin.y + 6, 12, 12)
                                         xRadius:3
                                         yRadius:3] stroke];
    }
    NSString *hex = self.cursorHex ?: @"#------";
    NSDictionary *hexAttrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:11 weight:NSFontWeightSemibold],
        NSForegroundColorAttributeName : NSColor.whiteColor,
    };
    [hex drawAtPoint:NSMakePoint(card.origin.x + 26, card.origin.y + 5) withAttributes:hexAttrs];
    [NSGraphicsContext restoreGraphicsState];

    [[NSColor colorWithWhite:1 alpha:0.32] setStroke];
    clip.lineWidth = 1.2;
    [clip stroke];
}

- (void)drawRect:(NSRect)dirty {
    BOOL hasDrag = !NSIsEmptyRect(self.hole);
    BOOL hasHover = !hasDrag && !NSIsEmptyRect(self.hoverRect);

    // Static GPU CALayer underneath paints the frozen screen at 0% CPU; Shade only draws scrim + clear hole!
    [[NSColor colorWithWhite:0 alpha:(hasDrag ? 0.34 : 0.18)] setFill];
    NSRectFillUsingOperation(dirty, NSCompositingOperationCopy);

    if (hasDrag) {
        NSRectFillUsingOperation(self.hole, NSCompositingOperationClear);
        NSBezierPath *outer = [NSBezierPath bezierPathWithRect:NSInsetRect(self.hole, -1, -1)];
        outer.lineWidth = 2.0;
        [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0] setStroke];
        [outer stroke];
        NSBezierPath *inner = [NSBezierPath bezierPathWithRect:NSInsetRect(self.hole, 0.5, 0.5)];
        inner.lineWidth = 1.0;
        [[NSColor colorWithWhite:1 alpha:0.65] setStroke];
        [inner stroke];

        NSString *dim =
            [NSString stringWithFormat:@"%d × %d", (int)round(self.hole.size.width),
                                       (int)round(self.hole.size.height)];
        NSDictionary *attrs = @{
            NSFontAttributeName :
                [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightSemibold],
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize sz = [dim sizeWithAttributes:attrs];
        CGFloat bw = sz.width + 14, bh = 22;
        CGFloat bx = MIN(MAX(8, self.hole.origin.x), self.bounds.size.width - bw - 8);
        CGFloat by = NSMaxY(self.hole) + 8;
        if (by + bh > self.bounds.size.height - 8)
            by = MAX(8, self.hole.origin.y - bh - 8);
        NSRect pill = NSMakeRect(bx, by, bw, bh);
        [[NSColor colorWithWhite:0.08 alpha:0.88] setFill];
        [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:6 yRadius:6] fill];
        [dim drawAtPoint:NSMakePoint(bx + 7, by + 4) withAttributes:attrs];
        return;
    }

    if (hasHover) {
        NSRectFillUsingOperation(self.hoverRect, NSCompositingOperationClear);
        [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:0.13] setFill];
        NSRectFillUsingOperation(self.hoverRect, NSCompositingOperationSourceOver);
        NSBezierPath *border =
            [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.hoverRect, -1, -1)
                                            xRadius:4
                                            yRadius:4];
        border.lineWidth = 2.0;
        [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0] setStroke];
        [border stroke];

        if (self.hoverLabel.length) {
            NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
            ps.lineBreakMode = NSLineBreakByTruncatingTail;
            NSDictionary *attrs = @{
                NSFontAttributeName : [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold],
                NSForegroundColorAttributeName : NSColor.whiteColor,
                NSParagraphStyleAttributeName : ps,
            };
            NSSize sz = [self.hoverLabel sizeWithAttributes:attrs];
            CGFloat bw = MIN(sz.width + 16, 300), bh = 22;
            CGFloat bx = MIN(MAX(8, self.hoverRect.origin.x), self.bounds.size.width - bw - 8);
            CGFloat by = NSMaxY(self.hoverRect) + 6;
            if (by + bh > self.bounds.size.height - 8)
                by = MAX(8, self.hoverRect.origin.y - bh - 6);
            NSRect pill = NSMakeRect(bx, by, bw, bh);
            [[NSColor colorWithRed:0.094 green:0.094 blue:0.106 alpha:0.92] setFill];
            [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:6 yRadius:6] fill];
            [self.hoverLabel drawInRect:NSMakeRect(bx + 8, by + 3, bw - 16, 16)
                         withAttributes:attrs];
        }
    }

    NSString *hint = self.hudToast.length
                         ? self.hudToast
                         : (self.hintText.length ? self.hintText
                                                 : L(@"点击选元素 · 拖拽自由框选 · Esc 取消",
                                                     @"Click an element · Drag to select · Esc cancels"));
    NSDictionary *attrs = @{
        NSFontAttributeName : [NSFont systemFontOfSize:12.5 weight:NSFontWeightMedium],
        NSForegroundColorAttributeName : NSColor.whiteColor,
    };
    NSSize sz = [hint sizeWithAttributes:attrs];
    CGFloat pw = sz.width + 26, ph = 30;
    NSRect pill = NSMakeRect((self.bounds.size.width - pw) / 2.0,
                             self.bounds.size.height - ph - 48, pw, ph);
    [[NSColor colorWithWhite:0.08 alpha:0.86] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:15 yRadius:15] fill];
    [hint drawAtPoint:NSMakePoint(pill.origin.x + 13, pill.origin.y + 7) withAttributes:attrs];
    [self drawLoupeIfNeeded];
}
@end

@interface Desk : NSObject <NSApplicationDelegate, NSMenuDelegate, AVCaptureFileOutputRecordingDelegate, NSWindowDelegate, NSSearchFieldDelegate, NSTextFieldDelegate>
@property(strong) NSStatusItem *item;
@property(strong) NSMenu *statusMenu;
@property(copy) NSString *target;
@property(copy) NSString *label;
@property(copy) NSString *pythonPath;
@property(strong) NSMenuItem *targetStatusItem;
@property(strong) NSMenuItem *openClientMenuItem;
@property(strong) NSMenuItem *capMenuItem;
@property(strong) NSMenuItem *pasteMenuItem;
@property(strong) NSMenuItem *quitMenuItem;
@property(strong) NSMenuItem *queueSendItem;
@property(strong) NSMenuItem *queueManageItem;
@property(strong) NSMenuItem *recordMenuItem;
@property(strong) NSMenuItem *dockToggleItem;
@property(strong) NSMenuItem *dockResetItem;
@property(strong) NSMenuItem *dockMenuQueueItem;
@property(strong) NSMenuItem *dockMenuHideAppItem;
@property(strong) NSMenuItem *updateMenuItem;
@property(strong) NSMenuItem *recentMenuItem;
@property(strong) NSMenuItem *verifyMenuItem;
@property(strong) NSMenuItem *lastMdMenuItem;
@property(weak) NSTextField *composeValLabel;
@property NSUInteger toastSeq;
@property(copy) NSString *lastSentMarkdown;
@property(strong) NSArray *filteredSessions;
@property(strong) NSTextField *historySearch;
@property(strong) ARSearchBar *historySearchBar;
@property(strong) NSScrollView *historyScroll;
@property(weak) ARActionButton *composeReceiverBtn;
@property(weak) ARActionButton *composeSendBtn;
@property(weak) ARActionButton *composeQueueBtn;
@property(weak) ARActionButton *composeMdBtn;
@property(weak) ARActionButton *composeCopyImgBtn;
@property(weak) NSTextField *composeSubLabel;
@property(weak) NSMutableDictionary *composeActiveInfo;
@property CGFloat composePanelWidth;
@property(weak) ComposePanel *composePanel;
@property(weak) ARBadgeIcon *composeBadge;
@property(weak) NSTextField *composeTitleLabel;
@property(weak) ARDynamicBox *composeToolBar;
@property(weak) ARDynamicBox *composeToolSep1;
@property(weak) ARDynamicBox *composeToolSep2;
@property(weak) ARActionButton *composeStrokeBtn;
@property NSInteger composeStrokeIndex;
@property(weak) ARActionButton *composeUndoBtn;
@property(weak) ARActionButton *composeRedoBtn;
@property(weak) ARActionButton *composeClearBtn;
@property(weak) ARDynamicBox *composePreviewFrame;
@property(weak) ARDynamicBox *composeZoomHud;
@property(weak) ARActionButton *composeZoomOutBtn;
@property(weak) ARActionButton *composeZoomResetBtn;
@property(weak) ARActionButton *composeZoomInBtn;
@property(weak) ARActionButton *composeExpandBtn;
@property(weak) ARInputBox *composeFieldBox;
@property(weak) ARInputBox *recordingFieldBox;
@property(weak) ARDynamicBox *composeFooter;
@property(weak) NSView *composeFooterLine;
@property CGFloat composeChipsMaxX;
@property BOOL composeExpanded;
@property NSRect composeNormalFrame;
@property(strong) NSPanel *toastPanel;
@property(strong) NSDictionary *updateInfo;
@property(strong) NSDictionary *integrations;
@property(strong) NSDictionary *extrasStatus;
@property(copy) NSString *installingExtra;
@property BOOL firstRunHint;
@property(strong) NSDictionary *storageStats;
@property(strong) NSDictionary *tokenSavings;
@property(weak) ARActionButton *composeSourceBtn;
@property(copy) NSString *composeSourcePath;
@property(strong) NSPanel *verifyPanel;
@property(strong) ARCompareView *verifyCompareView;
@property(copy) NSArray<NSScrollView *> *verifyPages;
@property(weak) ARActionButton *verifyZoomResetBtn;
@property BOOL verifyPageSyncing;
@property(strong) ARActionButton *verifyDiffBtn;
@property(strong) ARActionButton *verifyLayoutBtn;
@property(weak) ARActionButton *verifyAcceptBtn;
@property(weak) ARActionButton *verifyRejectBtn;
@property(weak) ARInputBox *verifyRejectBox;
@property(strong) NSTextField *verifyRejectField;
@property(strong) NSDictionary *verifyReport;
@property(strong) NSMutableArray<NSDictionary *> *verifyBatchItems;
@property(copy) NSString *verifyBatchReviewId;
@property NSInteger verifyBatchIndex;
@property(strong) NSDictionary *pendingVerifyInfo;
@property BOOL verifyUnavailable;
@property(strong) NSArray<NSButton *> *batchChecks;
@property(copy) NSString *batchSelectionKey;
@property(copy) NSSet *batchUnchecked;
@property(strong) NSButton *batchAll, *batchApprove;
@property(strong) NSTimer *verifyTimer;
@property(strong) NSTimer *liveSessionsTimer;
@property(copy) NSString *lastNotifiedVerifyId;
@property BOOL hasUnverifiedDesktopBatch;
@property(strong) NSMutableDictionary<NSString *, NSArray *> *sessionMemCache;
@property NSUInteger sessionPageLimit;
@property(strong) dispatch_queue_t axQueue;
@property(strong) dispatch_queue_t hoverAxQueue;
@property BOOL axFetchInFlight;
@property(copy) NSString *appVersion;
@property BOOL signingNeedsRestart, lastScreenGrant, lastAXGrant;
@property(copy) NSString *pendingPermission;
@property BOOL permissionExplained, bootstrapping;
@property BOOL checkingUpdate, updatingApp, signingStable, settingUpSigning, integratingAgent,
    pruningStorage;
@property EventHotKeyRef hotKeyRefA, hotKeyRefR;
@property(strong) NSArray<NSValue *> *pendingSecretRects, *detectedSecretRects;
@property(weak) NSView *secretBanner;
@property BOOL scanningSecrets;
@property BOOL verifying;
@property BOOL verifyRestoreClient;
@property(copy) NSString *verifySavedReason;
@property(strong) NSPanel *referencePanel;
@property NSInteger historyFilter;
@property(weak) NSTextField *secretLabel;
@property(strong) NSWindow *client;
@property(strong) ARSidebar *sidebar;
@property(strong) ARSheet *detail;
@property(strong) NSArray *agentRows, *sessions, *historyItems;
@property NSInteger selectedHistoryIndex;
@property NSInteger historyFocusIndex;
@property(strong) NSDictionary *selectedAgent, *chosen;
@property(copy) NSString *activeAgent, *activeSession, *folder;
@property(strong) NSTextField *notice;
@property(strong) NSTextField *search;
@property(strong) ARSearchBar *searchBar;
@property(strong) NSScrollView *conversations;
@property(strong) NSButton *connect, *folderButton;
@property BOOL showingSettings, showingHistory, binding, hasFfmpeg;
@property NSUInteger loadID, receiverGeneration;
- (NSDictionary *)bridge:(NSDictionary *)payload;
- (void)resumeReviewFromLink:(NSString *)rid;
@property(strong) NSMutableArray<NSMutableDictionary *> *queue;
@property(copy) NSSet<NSString *> *persistedQueueFiles;
@property(copy) NSString *recoveryDirectory;
@property BOOL queueReadOnly;
@property(copy) NSDictionary *queueReceipts;
@property(copy) NSDictionary *queueEditBefore;
@property(weak) NSMutableDictionary *queueEdited;
@property(strong) NSRunningApplication *lastTargetApp;
@property(strong) DockPanel *dockPanel;
@property(strong) DockGrip *grip;
@property(strong) DockPillButton *dockPickBtn;
@property(strong) DockPillButton *dockRecBtn;
@property(strong) DockPillButton *dockQueueBtn;
@property(strong) DockPillButton *dockSendBtn;
@property(strong) DockPillButton *dockVerifyBtn;
@property(strong) DockPillButton *dockCloseBtn;
@property(strong) NSTextField *dockReviewTitle;
@property(strong) DockPillButton *dockReviewAgentBtn;
@property(strong) DockPillButton *dockRevisionBtn;
@property(strong) DockPillButton *dockExitReviewBtn;
@property(strong) NSTextField *dockPermLabel;
@property(strong) DockPillButton *dockPermGrantBtn;
@property(strong) NSDictionary *activeReview;
@property NSUInteger reviewGeneration;
@property(copy) NSString *lastSeenReviewId;
@property(copy) NSString *pendingResumeReviewId;
@property NSInteger lastSeenReviewVersion;
@property double lastSeenRevisionAt;
@property BOOL reviewHasNewRevision;
@property NSInteger testScreenPermOverride;
@property(strong) NSTimer *reviewPollTimer;
@property(strong) NSTimer *dockTimer;
@property(strong) NSWindow *recBorderWindow;
@property(strong) AVCaptureSession *recSession;
@property(strong) AVCaptureMovieFileOutput *recOutput;
@property(copy) NSString *recPath;
@property(strong) NSMutableDictionary *recInfo;
@property(strong) NSDate *recStartDate;
@property(strong) NSTimer *recTimer;
@property(weak) ARMarkupCanvas *activeCanvas;
@property(weak) NSTextField *activeField;
@property(strong) NSArray<ARActionButton *> *markupToolBtns;
@property(strong) NSArray<NSButton *> *colorSwatchBtns;
@property(strong) AVPlayer *previewPlayer;
@property(weak) NSButton *previewPlayBtn;
@property(weak) NSImageView *previewThumbView;
@property(strong) NSWindow *queueWindow;
@property(copy) NSString *dockToast;
@property int lockFd;
@property BOOL dockEnabled;
@property BOOL dockDismissed;
@property BOOL busy;
@property BOOL sending;
@property BOOL continuousAnnotating;
@property BOOL liveDragging;
@property BOOL liveProbeBusy, liveCapturing;
@property NSUInteger liveEpoch, liveDepth;
@property pid_t livePID;
@property NSPoint livePoint;
@property NSRect liveWindow, liveViewport;
@property CFTimeInterval liveProbeTime, liveVisualTime, liveResumeAt;
@property(strong) NSTimer *liveTimer;
@property(copy) NSArray *liveCandidates, *liveVisuals;
@property(strong) NSValue *liveClick;
@property(copy) NSDictionary *livePressed;
- (void)tickLiveSelection;
- (void)invalidateLiveSelection;
- (void)paintLiveSelection;
- (NSRunningApplication *)liveTarget;
@property NSPoint liveDragStartQuartz;
@property NSPoint liveDragCurQuartz;
@property CFMachPortRef liveEventTap;
@property CFRunLoopSourceRef liveTapSource;
@property(strong) NSMutableArray<NSWindow *> *liveOverlayWindows;
@property(strong) NSMutableArray *liveOverlayViews;
@property(strong) NSPanel *quickNotePanel;
@property(weak) ARDynamicBox *quickNoteRoot;
@property(weak) ARDynamicBox *quickNoteThumbBox;
@property(weak) NSButton *quickNoteThumbHit;
@property(weak) NSTextField *quickNoteHeaderLbl;
@property(weak) NSTextField *quickNoteSubLbl;
@property(weak) ARActionButton *quickNoteCloseBtn;
@property(weak) NSTextField *quickNoteField;
@property(weak) ARInputBox *quickNoteFieldBox;
@property(weak) NSImageView *quickNoteThumbView;
@property(weak) ARDynamicBox *quickNoteSecretStrip;
@property(weak) NSTextField *quickNoteSecretBadge;
@property(weak) ARActionButton *quickNoteRedactBtn;
@property(strong) NSArray<NSValue *> *quickNoteSecretRects;
@property(strong) NSImage *quickNoteImage;
@property(strong) NSMutableDictionary *quickNoteInfo;
- (void)updateQuickNoteSecretLayoutAnimated:(BOOL)animated;
@property BOOL recPrepActive;
@property NSRect recPrepAppRect;
@property(strong) NSWindow *recPrepFrameWindow;
@property(strong) NSMutableArray<NSWindow *> *recPrepHandles;
@property(strong) NSPanel *recPrepMoveStrip;
@property(strong) NSPanel *recPrepBar;
@property(weak) NSTextField *recPrepDimLabel;
@property(strong) id recPrepKeyMonitor;
@property(strong) NSRunningApplication *recPrepTargetApp;
- (CGEventRef)handleLiveTapEvent:(CGEventRef)event type:(CGEventType)type;
@end

#include "LiveCapture.inc"

static NSString *pythonFromCliScript(NSString *cliPath) {
    NSFileManager *fm = NSFileManager.defaultManager;
    if (![fm isExecutableFileAtPath:cliPath])
        return nil;
    NSFileHandle *fh = [NSFileHandle fileHandleForReadingAtPath:cliPath];
    if (!fh)
        return nil;
    NSData *head = [fh readDataOfLength:256];
    [fh closeFile];
    NSString *text = [[NSString alloc] initWithData:head encoding:NSUTF8StringEncoding];
    if (![text hasPrefix:@"#!"])
        return nil;
    NSRange nl = [text rangeOfCharacterFromSet:NSCharacterSet.newlineCharacterSet];
    NSString *line = nl.location == NSNotFound ? text : [text substringToIndex:nl.location];
    NSString *shebang = [[line substringFromIndex:2]
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    if (!shebang.length)
        return nil;
    // Handle `#!/path/to/python` (and ignore `#!/usr/bin/env ...` indirection)
    NSString *exe = [shebang componentsSeparatedByString:@" "].firstObject;
    if (exe.length && ![exe hasSuffix:@"/env"] && [fm isExecutableFileAtPath:exe])
        return exe;
    return nil;
}

static NSString *resolvePythonPath(void) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *envPy = NSProcessInfo.processInfo.environment[@"AR_PYTHON"];
    if (envPy.length && [fm isExecutableFileAtPath:envPy])
        return envPy;
    if ([[NSBundle.mainBundle objectForInfoDictionaryKey:@"ARStandalone"] boolValue]) {
#if defined(__arm64__)
        NSString *path = @"Runtime/arm64/bin/python3";
#else
        NSString *path = @"Runtime/x86_64/bin/python3";
#endif
        return [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:path];
    }
    NSString *plistPy = [NSBundle.mainBundle objectForInfoDictionaryKey:@"ARPythonPath"];
    if ([plistPy isKindOfClass:NSString.class] && plistPy.length &&
        [fm isExecutableFileAtPath:plistPy])
        return plistPy;
    NSString *home = NSHomeDirectory();
    for (NSString *cli in @[
             [home stringByAppendingPathComponent:@".local/bin/agentreview"],
             @"/opt/homebrew/bin/agentreview",
             @"/usr/local/bin/agentreview",
         ]) {
        NSString *py = pythonFromCliScript(cli);
        if (py.length)
            return py;
    }
    for (NSString *cand in @[
             [home stringByAppendingPathComponent:@".local/share/uv/tools/agentreview-local/bin/python3"],
             [home stringByAppendingPathComponent:@".local/share/uv/tools/agentreview-local/bin/python"],
             [home stringByAppendingPathComponent:@".local/share/agentreview/.venv/bin/python"],
             [home stringByAppendingPathComponent:@".local/pipx/venvs/agentreview-local/bin/python"],
             [home stringByAppendingPathComponent:@"agentreview/.venv/bin/python"],
             @"/opt/homebrew/bin/python3",
             @"/usr/local/bin/python3",
         ]) {
        if ([fm isExecutableFileAtPath:cand])
            return cand;
    }
    return @"/usr/bin/python3";
}

static NSString *supportDir(void) {
    NSString *envHome = NSProcessInfo.processInfo.environment[@"AGENTREVIEW_HOME"];
    NSString *dir =
        envHome.length
            ? [envHome stringByExpandingTildeInPath]
            : [NSHomeDirectory()
                  stringByAppendingPathComponent:@"Library/Application Support/AgentReview"];
    [NSFileManager.defaultManager createDirectoryAtPath:dir
                            withIntermediateDirectories:YES
                                             attributes:@{NSFilePosixPermissions : @(0700)}
                                                  error:nil];
    return dir;
}

static NSString *arImageDigest(NSData *data) {
    if (!data.length || data.length>128*1024*1024) return nil;
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data.bytes,(CC_LONG)data.length,hash);
    char hex[2*CC_SHA256_DIGEST_LENGTH+1];
    for (int i=0;i<CC_SHA256_DIGEST_LENGTH;i++) snprintf(hex+i*2,3,"%02x",hash[i]);
    return @(hex);
}
static NSString *arQueueImagePath(NSDictionary *entry,BOOL baseline) {
    NSString *uuid=entry[baseline ? @"baseline_id" : @"media_id"];
    if (![uuid isKindOfClass:NSString.class] || ![[NSUUID alloc] initWithUUIDString:uuid]) return nil;
    NSString *dir=[supportDir() stringByAppendingPathComponent:@"queue-media"];
    return [dir stringByAppendingPathComponent:[uuid stringByAppendingString:@".png"]];
}
static BOOL arPrivateDirectory(NSString *path) {
    struct stat st;
    return path.length && !lstat(path.fileSystemRepresentation,&st) && S_ISDIR(st.st_mode) &&
           st.st_uid==geteuid() && !(st.st_mode & 0022);
}
static BOOL arPrivateFile(NSString *path, off_t limit) {
    struct stat st;
    return path.length && !lstat(path.fileSystemRepresentation,&st) && S_ISREG(st.st_mode) &&
           st.st_uid==geteuid() && st.st_nlink==1 && !(st.st_mode & 0022) && st.st_size<=limit;
}
static NSData *arReadQueueImage(NSDictionary *entry,BOOL baseline) {
    NSString *path=arQueueImagePath(entry,baseline);
    NSString *digest=entry[baseline ? @"baseline_digest":@"image_digest"];
    if (![digest isKindOfClass:NSString.class] || digest.length!=64 ||
        !arPrivateDirectory(supportDir()) || !arPrivateDirectory(path.stringByDeletingLastPathComponent) ||
        !arPrivateFile(path,128*1024*1024)) return nil;
    NSData *data=[NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:nil];
    return [arImageDigest(data) isEqual:digest] ? data : nil;
}

static NSString *queueStorePath(void) {
    return [supportDir() stringByAppendingPathComponent:@"queue.json"];
}

static NSArray<NSColor *> *markupPalette(void) {
    return @[
        [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0],
        [NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0],
        [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:1.0],
        [NSColor colorWithRed:0.063 green:0.725 blue:0.506 alpha:1.0],
        [NSColor colorWithRed:0.545 green:0.361 blue:0.965 alpha:1.0],
        [NSColor colorWithRed:0.110 green:0.125 blue:0.165 alpha:1.0],
    ];
}

static NSImage *cropShadeLocalRect(Shade *dsh, NSRect lr) {
    if (!dsh.backdrop || lr.size.width < 4 || lr.size.height < 4)
        return nil;
    NSRect norm = NSMakeRect(lr.origin.x / MAX(1, dsh.bounds.size.width),
                             lr.origin.y / MAX(1, dsh.bounds.size.height),
                             lr.size.width / MAX(1, dsh.bounds.size.width),
                             lr.size.height / MAX(1, dsh.bounds.size.height));
    return cropImageProportional(dsh.backdrop, norm);
}

static void openPrivacyPane(NSString *anchor) {
    NSString *urlStr =
        [NSString stringWithFormat:@"x-apple.systempreferences:com.apple.preference.security?%@",
                                   anchor];
    [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:urlStr]];
}

static OSStatus hotKey(EventHandlerCallRef call, EventRef event, void *data) {
    EventHotKeyID hkID = {0, 0};
    GetEventParameter(event, kEventParamDirectObject, typeEventHotKeyID, NULL, sizeof(hkID), NULL,
                      &hkID);
    dispatch_async(dispatch_get_main_queue(), ^{
      if (hkID.id == 2)
          [NSApp.delegate performSelector:@selector(toggleRecord:) withObject:nil];
      else
          [NSApp.delegate performSelector:@selector(capture:) withObject:nil];
    });
    return noErr;
}

static NSData *pngForCGImage(CGImageRef cg) {
    if (!cg)
        return nil;
    NSMutableData *out = [NSMutableData data];
    CGImageDestinationRef dest =
        CGImageDestinationCreateWithData((__bridge CFMutableDataRef)out, CFSTR("public.png"), 1, NULL);
    if (!dest)
        return nil;
    NSDictionary *opts = @{
        (__bridge NSString *)kCGImagePropertyPNGDictionary : @{
            (__bridge NSString *)kCGImagePropertyPNGCompressionFilter : @(0x08),
        },
    };
    CGImageDestinationAddImage(dest, cg, (__bridge CFDictionaryRef)opts);
    BOOL ok = CGImageDestinationFinalize(dest);
    CFRelease(dest);
    return ok ? out : nil;
}

static NSData *pngFor(NSImage *img) {
    if (!img)
        return nil;
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (cg) {
        NSData *fast = pngForCGImage(cg);
        if (fast.length)
            return fast;
    }
    NSBitmapImageRep *rep = [NSBitmapImageRep imageRepWithData:img.TIFFRepresentation];
    return [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}

static NSData *pngForAIImage(NSImage *img, NSString *visionMode, NSSize *outOrigPx) {
    if (!img)
        return nil;
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg)
        return pngFor(img);
    size_t pw = CGImageGetWidth(cg), ph = CGImageGetHeight(cg);
    if (outOrigPx)
        *outOrigPx = NSMakeSize((CGFloat)pw, (CGFloat)ph);
    NSInteger maxSide = 1008;
    if ([visionMode isEqualToString:@"eco"])
        maxSide = 756;
    else if ([visionMode isEqualToString:@"original"])
        maxSide = 0;
    if (maxSide > 0 && (NSInteger)MAX(pw, ph) > maxSide) {
        double ratio = (double)maxSide / (double)MAX(pw, ph);
        NSInteger rawW = MAX(1, (NSInteger)llround((double)pw * ratio));
        NSInteger rawH = MAX(1, (NSInteger)llround((double)ph * ratio));
        size_t nw = (size_t)(rawW/28*28 >= rawW*0.98 ? rawW/28*28 : rawW);
        size_t nh = (size_t)(rawH/28*28 >= rawH*0.98 ? rawH/28*28 : rawH);
        CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGContextRef ctx = CGBitmapContextCreate(NULL, nw, nh, 8, nw * 4, cs,
                                                 kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
        if (cs)
            CGColorSpaceRelease(cs);
        if (ctx) {
            CGContextSetInterpolationQuality(ctx, kCGInterpolationHigh);
            CGContextDrawImage(ctx, CGRectMake(0, 0, nw, nh), cg);
            CGImageRef scaled = CGBitmapContextCreateImage(ctx);
            CGContextRelease(ctx);
            if (scaled) {
                NSData *data = pngForCGImage(scaled);
                CGImageRelease(scaled);
                if (data.length)
                    return data;
            }
        }
    }
    return pngForCGImage(cg) ?: pngFor(img);
}

static void alert(NSString *title, NSString *message) {
    NSAlert *a = arMakeAlert();
    a.icon = arAppBrandIcon();
    a.messageText = title;
    a.informativeText = message;
    a.window.appearance = NSApp.effectiveAppearance;
    [a runModal];
}

static DockPillButton *makeDockButton(NSString *title, id target, SEL action, NSColor *bg,
                                      NSColor *hoverBg, NSColor *fg) {
    DockPillButton *b = [[DockPillButton alloc] initWithFrame:NSZeroRect];
    b.bordered = NO;
    b.title = @"";
    b.pillTitle = title;
    b.fillColor = bg;
    b.hoverColor = hoverBg;
    b.textColor = fg;
    b.target = target;
    b.action = action;
    return b;
}

// Inspect the running process. A replacement on disk may already have another signature.
static BOOL arCertificateSigned(void) {
    SecCodeRef code = NULL;
    if (SecCodeCopySelf(kSecCSDefaultFlags, &code) != errSecSuccess) return NO;
    CFDictionaryRef info = NULL;
    OSStatus status = SecCodeCopySigningInformation(code, kSecCSSigningInformation, &info);
    CFRelease(code);
    NSDictionary *attributes = CFBridgingRelease(info);
    return status == errSecSuccess && [attributes[(__bridge NSString *)kSecCodeInfoCertificates] count] > 0;
}

static NSArray<NSString *> *arPermissionResetArguments(BOOL accessibility) {
    return @[@"reset", accessibility ? @"Accessibility" : @"ScreenCapture", @"local.agentreview.desktop"];
}

static NSArray<NSString *> *arRestartArguments(NSString *bundle, NSDictionary *environment, NSString *permission) {
    NSMutableArray *args=[@[@"-n",@"-g",bundle,@"--env",@"AR_RESTART=1"] mutableCopy];
    for (NSString *key in @[@"AGENTREVIEW_HOME",@"AGENTREVIEW_CONFIG_HOME",@"AGENTREVIEW_PORT",
                           @"AGENTREVIEW_T3",@"AR_PYTHON"]) {
        if ([environment[key] length])
            [args addObjectsFromArray:@[@"--env",[NSString stringWithFormat:@"%@=%@",key,environment[key]]]];
    }
    // Never propagate a stale receiver or inherit a live chat from the parent.
    if (environment[@"AR_MANUAL_ONLY"]) {
        [args addObjectsFromArray:@[@"--env",@"AR_MANUAL_ONLY=1",@"--env",
                                    [@"AR_LABEL=" stringByAppendingString:L(@"手动复制",@"Manual Copy")]]];
    }
    if ([@[@"ScreenCapture",@"Accessibility"] containsObject:permission ?: @""])
        [args addObjectsFromArray:@[@"--env", [@"AR_RECHECK_PERMISSION=" stringByAppendingString:permission]]];
    return args;
}

@implementation Desk
- (instancetype)init {
    self = [super init];
    if (self) {
        _queue = [NSMutableArray array];
        _sessionMemCache = [NSMutableDictionary dictionary];
        _sessionPageLimit = 40;
        _axQueue = dispatch_queue_create("local.agentreview.ax", DISPATCH_QUEUE_SERIAL);
        _hoverAxQueue = dispatch_queue_create(
            "local.agentreview.hoverax",
            dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0));
        _lockFd = -1;
        id savedDock = [NSUserDefaults.standardUserDefaults objectForKey:@"ARDockEnabled"];
        _dockEnabled = savedDock ? [savedDock boolValue] : YES;
    }
    return self;
}

- (void)setupEditMenu {
    NSMenu *mainMenu = [NSMenu new];
    NSMenuItem *appItem = [NSMenuItem new];
    [mainMenu addItem:appItem];
    NSMenuItem *editItem = [NSMenuItem new];
    [mainMenu addItem:editItem];
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:L(@"编辑", @"Edit")];
    [editMenu addItemWithTitle:L(@"撤销", @"Undo") action:@selector(undo:) keyEquivalent:@"z"];
    NSMenuItem *redo = [editMenu addItemWithTitle:L(@"重做", @"Redo") action:@selector(redo:) keyEquivalent:@"Z"];
    redo.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [editMenu addItem:NSMenuItem.separatorItem];
    [editMenu addItemWithTitle:L(@"剪切", @"Cut") action:@selector(cut:) keyEquivalent:@"x"];
    [editMenu addItemWithTitle:L(@"拷贝", @"Copy") action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:L(@"粘贴", @"Paste") action:@selector(paste:) keyEquivalent:@"v"];
    [editMenu addItemWithTitle:L(@"全选", @"Select All") action:@selector(selectAll:) keyEquivalent:@"a"];
    editItem.submenu = editMenu;
    NSApp.mainMenu = mainMenu;
}

- (NSString *)currentDestination {
    if (getenv("AR_MANUAL_ONLY")) return @"";
    if (self.activeReview) {
        id t = self.activeReview[@"target"];
        return [t isKindOfClass:NSString.class] ? t : @"";
    }
    return self.target ?: NSProcessInfo.processInfo.environment[@"T3CODE_THREAD_ID"] ?: @"";
}
- (NSString *)currentReviewId {
    id rid = self.activeReview[@"review_id"];
    return [rid isKindOfClass:NSString.class] ? rid : @"";
}
- (NSDictionary *)currentReviewContext {
    if (!self.activeReview || ![self currentReviewId].length) return nil;
    return @{
        @"review_id" : [self currentReviewId],
        @"version" : self.activeReview[@"version"] ?: @1,
        @"kind" : self.activeReview[@"kind"] ?: @"file",
        @"name" : self.activeReview[@"name"] ?: @"",
        @"deliverable_path" : self.activeReview[@"deliverable_path"] ?: @"",
        @"deliverable_url" : self.activeReview[@"deliverable_url"] ?: @"",
    };
}
- (BOOL)hasScreenPermissionForDock {
    if (self.testScreenPermOverride < 0 || getenv("AR_TEST_NO_SCREEN_PERM"))
        return NO;
    if (self.testScreenPermOverride > 0)
        return YES;
    return CGPreflightScreenCaptureAccess();
}
#include "Queue.inc"


- (BOOL)registerGlobalHotkeys {
    if (self.hotKeyRefA) {
        UnregisterEventHotKey(self.hotKeyRefA);
        self.hotKeyRefA = NULL;
    }
    if (self.hotKeyRefR) {
        UnregisterEventHotKey(self.hotKeyRefR);
        self.hotKeyRefR = NULL;
    }
    uint32_t codeA = kVK_ANSI_A, modsA = optionKey | shiftKey;
    uint32_t codeR = kVK_ANSI_R, modsR = optionKey | shiftKey;
    arLoadHotkey(ARHotkeyAnnotateKey, kVK_ANSI_A, optionKey | shiftKey, &codeA, &modsA);
    arLoadHotkey(ARHotkeyRecordKey, kVK_ANSI_R, optionKey | shiftKey, &codeR, &modsR);

    EventHotKeyRef refA = NULL, refR = NULL;
    BOOL okA = !RegisterEventHotKey(codeA, modsA, (EventHotKeyID){'ARvw', 1},
                                    GetApplicationEventTarget(), 0, &refA);
    BOOL okR = !RegisterEventHotKey(codeR, modsR, (EventHotKeyID){'ARvw', 2},
                                    GetApplicationEventTarget(), 0, &refR);
    self.hotKeyRefA = okA ? refA : NULL;
    self.hotKeyRefR = okR ? refR : NULL;

    if (self.capMenuItem) {
        self.capMenuItem.keyEquivalent = arKeyEquivalent(codeA);
        self.capMenuItem.keyEquivalentModifierMask = arCarbonToCocoaMods(modsA);
    }
    if (self.recordMenuItem) {
        self.recordMenuItem.keyEquivalent = arKeyEquivalent(codeR);
        self.recordMenuItem.keyEquivalentModifierMask = arCarbonToCocoaMods(modsR);
    }
    if (self.item.button) {
        self.item.button.toolTip = [NSString
            stringWithFormat:@"AgentReview · %@ %@ · %@ %@", arHotkeySummary(codeA, modsA),
                             L(@"批注", @"Annotate"), arHotkeySummary(codeR, modsR),
                             L(@"录屏", @"Record")];
    }
    return okA;
}

- (void)showStartupError:(NSString *)reason {
    NSAlert *a=arMakeAlert();
    a.messageText=L(@"未能连接本机服务",@"Local service unavailable");
    NSString *hint=reason.length ? reason :
        ([self isStandalone] ? L(@"请重试。若仍然无法启动，请用完整的独立版替换应用。",
                                  @"Try again. If startup still fails, replace the app with a fresh standalone copy.")
                             : L(@"请检查本机安装，或从发布页下载完整安装包。",
                                  @"Check your local installation or download the app from Releases."));
    a.informativeText=[hint stringByAppendingString:
        L(@"\n现有批注会保留，离线也可以使用本地练习。",
          @"\nSaved notes are kept. You can still practice offline.")];
    [a addButtonWithTitle:L(@"重新连接",@"Reconnect")];
    [a addButtonWithTitle:L(@"本地练习",@"Practice")];
    [a addButtonWithTitle:L(@"下载应用",@"Releases")];
    [a addButtonWithTitle:L(@"稍后",@"Later")].keyEquivalent=@"\e";
    NSModalResponse action=[a runModal];
    if (action==NSAlertFirstButtonReturn) [self bootstrapLocalService];
    if (action==NSAlertSecondButtonReturn) [self practiceCapture:nil];
    if (action==NSAlertThirdButtonReturn) [self openReleasePage:nil];
}

- (void)bootstrapLocalService {
    if (self.bootstrapping) return;
    self.bootstrapping=YES;
    NSUInteger initialReceiver=self.receiverGeneration;
    NSUInteger initialReview=self.reviewGeneration;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSDictionary *reply=[self bridge:@{@"bootstrap":@YES}];
        dispatch_async(dispatch_get_main_queue(), ^{
            self.bootstrapping=NO;
            if (self.receiverGeneration!=initialReceiver || self.binding) return;
            if (!reply[@"label"]) {
                self.label=L(@"本机服务不可用",@"Local service unavailable");
                [self updateLabel];
                if (!self.busy && !self.recSession && !NSApp.modalWindow)
                    [self showStartupError:reply[@"error"]];
                return;
            }
            self.target = reply[@"target"] ?: @"";
            self.label = reply[@"label"];
            if (self.target.length && self.label.length && ![self.target hasPrefix:@"online:"])
                arRecordRecentReceiver(self.target, self.label, @"", @"", @"");
            [self updateLabel];
            if (self.reviewGeneration==initialReview && [reply[@"active_review"] isKindOfClass:NSDictionary.class])
                [self applyActiveReviewState:reply[@"active_review"]];
            if ([reply[@"first_run"] boolValue]) {
                self.firstRunHint=![NSUserDefaults.standardUserDefaults boolForKey:@"ARWelcomeDismissed"];
                [self showClient:nil];
            } else if (self.client.visible) {
                [self refreshCatalog:nil];
            }
        });
    });
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.signingStable = arCertificateSigned();
    self.pythonPath = resolvePythonPath();
    [self setupEditMenu];
    EventTypeSpec type = {kEventClassKeyboard, kEventHotKeyPressed};
    BOOL handlerOk = !InstallApplicationEventHandler(hotKey, 1, &type, NULL, NULL);
    BOOL hotkeyOk = handlerOk && [self registerGlobalHotkeys];
    if (!hotkeyOk) {
        uint32_t cA = kVK_ANSI_A, mA = optionKey | shiftKey;
        arLoadHotkey(ARHotkeyAnnotateKey, kVK_ANSI_A, optionKey | shiftKey, &cA, &mA);
        alert([NSString stringWithFormat:L(@"全局快捷键 %@ 已被其他应用占用",
                                           @"Shortcut %@ is already in use"),
                                         arHotkeySummary(cA, mA)],
              L(@"AgentReview 仍已启动，可在「通用设置 → 快捷键」中修改为其他快捷键。",
                @"AgentReview is still running. You can customize the shortcut in General Settings."));
    }

    self.item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
    self.item.button.image = statusIcon();
    self.item.button.imagePosition = NSImageLeft;
    self.item.button.title = @"";

    self.hasUnverifiedDesktopBatch = YES;
    [self ensureVerifyPollTimer];
    self.target = getenv("AR_MANUAL_ONLY") ? @"" : NSProcessInfo.processInfo.environment[@"AR_TARGET"];
    self.label = NSProcessInfo.processInfo.environment[@"AR_LABEL"] ?: L(@"自动适配", @"Auto");
    if (self.target.length && self.label.length && ![self.target hasPrefix:@"online:"])
        arRecordRecentReceiver(self.target, self.label, @"", @"", @"");

    NSMenu *menu = [NSMenu new];
    menu.delegate = self;
    NSImage *(^menuSym)(NSString *) = ^NSImage *(NSString *sym) {
        NSImageSymbolConfiguration *cfg =
            [NSImageSymbolConfiguration configurationWithPointSize:13.0 weight:NSFontWeightRegular];
        NSImage *img = [[NSImage imageWithSystemSymbolName:sym accessibilityDescription:nil]
            imageWithSymbolConfiguration:cfg];
        img.template = YES;
        return img;
    };

    self.targetStatusItem = [menu addItemWithTitle:@"" action:nil keyEquivalent:@""];
    self.targetStatusItem.enabled = NO;
    self.recentMenuItem =
        [menu addItemWithTitle:L(@"快速切换会话", @"Switch Receiver")
                        action:nil
                 keyEquivalent:@""];
    self.recentMenuItem.image = menuSym(@"arrow.left.arrow.right");
    self.recentMenuItem.submenu = [NSMenu new];
    self.updateMenuItem =
        [menu addItemWithTitle:L(@"发现新版本…", @"Update Available…")
                        action:@selector(openUpdateSettings:)
                 keyEquivalent:@""];
    self.updateMenuItem.image = menuSym(@"arrow.down.circle");
    self.updateMenuItem.target = self;
    self.updateMenuItem.hidden = YES;
    [menu addItem:NSMenuItem.separatorItem];

    self.verifyMenuItem =
        [menu addItemWithTitle:L(@"验收对比…", @"Visual Verify…")
                        action:@selector(triggerPendingVerify:)
                 keyEquivalent:@""];
    self.verifyMenuItem.image = menuSym(@"checkmark.seal");
    self.verifyMenuItem.target = self;
    self.verifyMenuItem.hidden = YES;

    self.capMenuItem =
        [menu addItemWithTitle:L(@"点选 / 框选批注", @"Annotate Screen")
                        action:@selector(capture:)
                 keyEquivalent:@"a"];
    self.capMenuItem.image = menuSym(@"viewfinder");
    self.capMenuItem.target = self;

    self.recordMenuItem =
        [menu addItemWithTitle:L(@"选区录屏", @"Record Region")
                        action:@selector(toggleRecord:)
                 keyEquivalent:@"r"];
    self.recordMenuItem.image = menuSym(@"record.circle");
    self.recordMenuItem.target = self;

    self.queueSendItem =
        [menu addItemWithTitle:L(@"发送待发队列 (0)", @"Send Queue (0)")
                        action:@selector(sendQueue:)
                 keyEquivalent:@""];
    self.queueSendItem.image = menuSym(@"paperplane");
    self.queueSendItem.target = self;
    self.queueSendItem.hidden = YES;

    self.queueManageItem =
        [menu addItemWithTitle:L(@"管理待发队列 (0)…", @"Manage Queue (0)…")
                        action:@selector(manageQueue:)
                 keyEquivalent:@""];
    self.queueManageItem.image = menuSym(@"tray.full");
    self.queueManageItem.target = self;
    self.queueManageItem.hidden = YES;

    // Power & low-frequency actions tucked cleanly into a tidy submenu
    NSMenuItem *moreItem =
        [menu addItemWithTitle:L(@"更多工具", @"More Tools") action:nil keyEquivalent:@""];
    moreItem.image = menuSym(@"ellipsis.circle");
    NSMenu *moreMenu = [NSMenu new];
    moreItem.submenu = moreMenu;

    NSMenuItem *frozenItem =
        [moreMenu addItemWithTitle:L(@"冻结截屏（抓下拉/悬停菜单）", @"Freeze & Capture (Hover/Menus)")
                            action:@selector(captureFrozenNow:)
                     keyEquivalent:@""];
    frozenItem.image = menuSym(@"snowflake");
    frozenItem.target = self;

    NSMenuItem *timedItem =
        [moreMenu addItemWithTitle:L(@"3 秒后截图", @"Capture in 3 Seconds")
                            action:@selector(timedCapture:)
                     keyEquivalent:@""];
    timedItem.image = menuSym(@"timer");
    timedItem.target = self;

    self.pasteMenuItem =
        [moreMenu addItemWithTitle:L(@"从剪贴板批注", @"Annotate from Clipboard")
                            action:@selector(pasteShot:)
                     keyEquivalent:@""];
    self.pasteMenuItem.image = menuSym(@"doc.on.clipboard");
    self.pasteMenuItem.target = self;

    [moreMenu addItem:NSMenuItem.separatorItem];

    NSMenuItem *restoreItem =
        [moreMenu addItemWithTitle:L(@"恢复上次草稿…", @"Restore Last Draft…")
                            action:@selector(restoreDraft:)
                     keyEquivalent:@""];
    restoreItem.image = menuSym(@"clock.arrow.circlepath");
    restoreItem.target = self;

    NSMenuItem *drafts =
        [moreMenu addItemWithTitle:L(@"自动保存本机草稿", @"Autosave Local Drafts")
                            action:@selector(toggleDrafts:)
                     keyEquivalent:@""];
    drafts.target = self;
    drafts.state = [NSUserDefaults.standardUserDefaults boolForKey:@"saveDrafts"]
                       ? NSControlStateValueOn
                       : NSControlStateValueOff;

    [moreMenu addItem:NSMenuItem.separatorItem];

    NSMenuItem *practiceItem =
        [moreMenu addItemWithTitle:L(@"练习标注（本地示例）", @"Practice (Local Sample)")
                            action:@selector(practiceCapture:)
                     keyEquivalent:@""];
    practiceItem.image = menuSym(@"play");
    practiceItem.target = self;

    NSMenuItem *blockItem =
        [moreMenu addItemWithTitle:L(@"禁止或恢复当前应用采集…", @"Block or Allow Current App…")
                            action:@selector(toggleCaptureBlock:)
                     keyEquivalent:@""];
    blockItem.image = menuSym(@"hand.raised");
    blockItem.target = self;

    self.dockResetItem =
        [moreMenu addItemWithTitle:L(@"恢复悬浮条自动定位", @"Reset Dock Position")
                            action:@selector(resetPlacement:)
                     keyEquivalent:@""];
    self.dockResetItem.image = menuSym(@"arrow.counterclockwise");
    self.dockResetItem.target = self;

    self.lastMdMenuItem =
        [moreMenu addItemWithTitle:L(@"复制上一条批注 MD", @"Copy Last Batch MD")
                            action:@selector(copyLastMarkdown:)
                     keyEquivalent:@""];
    self.lastMdMenuItem.image = menuSym(@"doc.on.doc");
    self.lastMdMenuItem.target = self;
    self.lastMdMenuItem.hidden = YES;

    [menu addItem:NSMenuItem.separatorItem];

    self.dockToggleItem =
        [menu addItemWithTitle:L(@"隐藏悬浮条", @"Hide Dock")
                        action:@selector(toggleDockEnabled:)
                 keyEquivalent:@""];
    self.dockToggleItem.image = menuSym(@"dock.rectangle");
    self.dockToggleItem.target = self;

    self.openClientMenuItem =
        [menu addItemWithTitle:L(@"打开 AgentReview…", @"Open AgentReview…")
                        action:@selector(showClient:)
                 keyEquivalent:@","];
    self.openClientMenuItem.image = menuSym(@"macwindow");
    self.openClientMenuItem.target = self;

    [menu addItem:NSMenuItem.separatorItem];
    self.quitMenuItem =
        [menu addItemWithTitle:L(@"退出 AgentReview", @"Quit AgentReview")
                        action:@selector(quit:)
                 keyEquivalent:@"q"];
    self.quitMenuItem.target = self;
    [self registerGlobalHotkeys];
    [self updateLabel];
    [self refreshPermissionMenu];

    self.statusMenu = menu;
    self.item.menu = nil;
    self.item.button.target = self;
    self.item.button.action = @selector(statusItemClicked:);
    [self.item.button sendActionOn:(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)];
    [self loadQueueFromDisk];
    [self showQueueRecovery];
    [self performSelector:@selector(recoverQueueReceipts) withObject:nil afterDelay:0.6];

    [self setupFloatingDock];
    [NSDistributedNotificationCenter.defaultCenter
        addObserver:self
           selector:@selector(handleReviewContextNotification:)
               name:@"local.agentreview.review_context"
             object:arHomeScopeTag()];
    [NSDistributedNotificationCenter.defaultCenter
        addObserver:self
           selector:@selector(handleHistoryActivity:)
               name:@"local.agentreview.activity"
             object:arHomeScopeTag()];
    [NSWorkspace.sharedWorkspace.notificationCenter
        addObserver:self
           selector:@selector(workspaceAppChanged:)
               name:NSWorkspaceDidActivateApplicationNotification
             object:nil];
    [NSNotificationCenter.defaultCenter
        addObserver:self
           selector:@selector(screensChanged:)
               name:NSApplicationDidChangeScreenParametersNotification
             object:nil];
    self.dockTimer = [NSTimer scheduledTimerWithTimeInterval:0.85
                                                      target:self
                                                    selector:@selector(syncFloatingDock)
                                                    userInfo:nil
                                                     repeats:YES];

    NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments;
    if (args.count >= 2 && ![args[1] hasPrefix:@"-"]) {
        NSString *pidStr =
            [NSString stringWithFormat:@"%d", NSProcessInfo.processInfo.processIdentifier];
        [pidStr writeToFile:args[1] atomically:YES encoding:NSUTF8StringEncoding error:nil];
    }

    if (!NSProcessInfo.processInfo.environment[@"AR_LABEL"]) {
        [self bootstrapLocalService];
    } else {
        if (!getenv("AR_MANUAL_ONLY")) dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
          [self bridge:@{@"prewarm" : @YES}];
        });
        self.firstRunHint = getenv("AR_FIRST_RUN") && ![NSUserDefaults.standardUserDefaults boolForKey:@"ARWelcomeDismissed"];
        if (getenv("AR_FIRST_RUN") || getenv("AR_SHOW_CLIENT") || getenv("AR_MANUAL_ONLY"))
            [self performSelector:@selector(showClient:) withObject:nil afterDelay:0.2];
    }
    [self syncFloatingDock];
    NSString *recheck=NSProcessInfo.processInfo.environment[@"AR_RECHECK_PERMISSION"];
    if ([@[@"ScreenCapture",@"Accessibility"] containsObject:recheck ?: @""]) {
        self.pendingPermission=recheck;
        [self performSelector:@selector(recheckPermission:) withObject:nil afterDelay:0.35];
    }
    [self performSelector:@selector(checkUpdateSilent) withObject:nil afterDelay:3.0];
    if (self.pendingResumeReviewId.length) {
        NSString *rid = self.pendingResumeReviewId;
        self.pendingResumeReviewId = nil;
        [self resumeReviewFromLink:rid];
    }
}

- (void)application:(NSApplication *)application openURLs:(NSArray<NSURL *> *)urls {
    for (NSURL *url in urls) {
        if (![[url.scheme lowercaseString] isEqualToString:@"agentreview"] ||
            ![[url.host lowercaseString] isEqualToString:@"resume"] || url.query.length ||
            url.fragment.length)
            continue;
        NSArray<NSString *> *parts = url.pathComponents;
        if (parts.count != 2)
            continue;
        NSString *rid = parts[1].lowercaseString;
        NSRegularExpression *re = [NSRegularExpression regularExpressionWithPattern:@"^[0-9a-f]{32}$"
                                                                                options:0
                                                                                  error:nil];
        NSRange all = NSMakeRange(0, rid.length);
        if (![re firstMatchInString:rid options:0 range:all])
            continue;
        self.pendingResumeReviewId = rid;
        if (self.pythonPath.length) {
            self.pendingResumeReviewId = nil;
            [self resumeReviewFromLink:rid];
        } else {
            // LaunchServices can deliver openURLs before didFinishLaunching on
            // a cold start. Retry after initialization instead of dropping it.
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.5 * NSEC_PER_SEC)),
                           dispatch_get_main_queue(), ^{
                if (self.pendingResumeReviewId.length && self.pythonPath.length) {
                    NSString *pending = self.pendingResumeReviewId;
                    self.pendingResumeReviewId = nil;
                    [self resumeReviewFromLink:pending];
                }
            });
        }
        break;
    }
}

- (void)resumeReviewFromLink:(NSString *)rid {
    if (!rid.length)
        return;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSDictionary *reply = [self bridge:@{@"client" : @"resume_link", @"id" : rid}];
        dispatch_async(dispatch_get_main_queue(), ^{
            if ([reply[@"error"] length]) {
                [self showFloatingHudToast:reply[@"error"]];
                return;
            }
            self.dockDismissed = NO;
            [NSApp activateIgnoringOtherApps:YES];
            [self refreshActiveReview:nil];
        });
    });
}

- (void)setupFloatingDock {
    self.dockPanel =
        [[DockPanel alloc] initWithContentRect:NSMakeRect(0, 0, 224, 38)
                                     styleMask:NSWindowStyleMaskBorderless |
                                               NSWindowStyleMaskNonactivatingPanel
                                       backing:NSBackingStoreBuffered
                                         defer:NO];
    self.dockPanel.level = NSFloatingWindowLevel;
    self.dockPanel.collectionBehavior =
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    self.dockPanel.opaque = NO;
    self.dockPanel.backgroundColor = NSColor.clearColor;
    self.dockPanel.hasShadow = YES;
    self.dockPanel.ignoresMouseEvents = NO;

    // High-contrast deep obsidian capsule (immune to macOS 26 Liquid Glass gray-wash over white pages)
    ARDockCapsuleView *pill = [[ARDockCapsuleView alloc] initWithFrame:NSMakeRect(0, 0, 224, 38)];
    pill.wantsLayer = YES;
    NSMenu *dockMenu = [NSMenu new];
    dockMenu.delegate = self;
    [dockMenu addItemWithTitle:L(@"打开 AgentReview…", @"Open AgentReview…")
                        action:@selector(showClient:)
                 keyEquivalent:@""]
        .target = self;
    self.dockMenuQueueItem =
        [dockMenu addItemWithTitle:L(@"管理待发队列…", @"Manage Queue…")
                            action:@selector(manageQueue:)
                     keyEquivalent:@""];
    self.dockMenuQueueItem.target = self;
    [dockMenu addItem:NSMenuItem.separatorItem];
    [dockMenu addItemWithTitle:L(@"恢复悬浮条自动定位", @"Reset Dock Position")
                        action:@selector(resetPlacement:)
                 keyEquivalent:@""]
        .target = self;
    self.dockMenuHideAppItem =
        [dockMenu addItemWithTitle:L(@"不在当前应用显示悬浮条", @"Hide Dock in This App")
                            action:@selector(hideDockForCurrentApp:)
                     keyEquivalent:@""];
    self.dockMenuHideAppItem.target = self;
    [dockMenu addItemWithTitle:L(@"隐藏悬浮条", @"Hide Floating Dock")
                        action:@selector(snoozeDock:)
                 keyEquivalent:@""]
        .target = self;
    pill.menu = dockMenu;
    self.dockPanel.contentView = pill;
    self.grip=[[DockGrip alloc] initWithFrame:NSMakeRect(0,0,25,38)];
    self.grip.toolTip=L(@"拖动悬浮条 · 菜单栏可恢复自动定位", @"Drag dock to move · Reset placement from menu bar");
    [pill addSubview:self.grip];

    self.dockPickBtn = makeDockButton(
        L(@"批注", @"Annotate"), self, @selector(capture:),
        [NSColor colorWithWhite:1.0 alpha:0.09],
        [NSColor colorWithWhite:1.0 alpha:0.17], NSColor.whiteColor);
    self.dockPickBtn.symbolName = @"viewfinder";
    self.dockPickBtn.symbolColor = [NSColor colorWithRed:0.490 green:0.827 blue:0.988 alpha:1.0];

    self.dockRecBtn = makeDockButton(L(@"录制", @"Record"), self, @selector(toggleRecord:),
                                     [NSColor colorWithWhite:1.0 alpha:0.09],
                                     [NSColor colorWithWhite:1.0 alpha:0.17],
                                     [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0]);
    self.dockRecBtn.symbolName = @"record.circle.fill";
    self.dockRecBtn.symbolColor = [NSColor colorWithRed:1.0 green:0.345 blue:0.365 alpha:1.0];

    self.dockSendBtn = makeDockButton(
        L(@"发送", @"Send"), self, @selector(sendQueue:),
        [NSColor colorWithRed:0.145 green:0.435 blue:0.965 alpha:1.0],
        [NSColor colorWithRed:0.114 green:0.345 blue:0.865 alpha:1.0], NSColor.whiteColor);
    self.dockSendBtn.symbolName = @"paperplane.fill";

    self.dockVerifyBtn = makeDockButton(
        L(@"待验收", @"Verify"), self, @selector(triggerPendingVerify:),
        [NSColor colorWithRed:0.063 green:0.651 blue:0.325 alpha:1.0],
        [NSColor colorWithRed:0.047 green:0.545 blue:0.271 alpha:1.0], NSColor.whiteColor);
    self.dockVerifyBtn.symbolName = @"checkmark.seal.fill";
    self.dockVerifyBtn.hidden = YES;

    self.dockCloseBtn = makeDockButton(@"", self, @selector(snoozeDock:), NSColor.clearColor,
                                       [NSColor colorWithWhite:1 alpha:0.16],
                                       [NSColor colorWithWhite:0.84 alpha:1.0]);
    self.dockCloseBtn.symbolName = @"xmark";

    self.dockQueueBtn = makeDockButton(
        L(@"队列", @"Queue"), self, @selector(manageQueue:),
        [NSColor colorWithWhite:1.0 alpha:0.10],
        [NSColor colorWithWhite:1.0 alpha:0.20],
        [NSColor colorWithRed:0.937 green:0.953 blue:0.980 alpha:1.0]);
    self.dockQueueBtn.symbolName = @"list.bullet";
    self.dockQueueBtn.hidden = YES;

    self.dockReviewTitle = [NSTextField labelWithString:@""];
    self.dockReviewTitle.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    self.dockReviewTitle.textColor = [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0];
    self.dockReviewTitle.lineBreakMode = NSLineBreakByTruncatingMiddle;
    self.dockReviewTitle.usesSingleLineMode = YES;
    self.dockReviewTitle.hidden = YES;

    self.dockReviewAgentBtn = makeDockButton(
        @"", self, @selector(showClient:),
        [NSColor colorWithWhite:1.0 alpha:0.11],
        [NSColor colorWithWhite:1.0 alpha:0.20],
        [NSColor colorWithRed:0.749 green:0.859 blue:0.996 alpha:1.0]);
    self.dockReviewAgentBtn.symbolName = @"paperplane";
    self.dockReviewAgentBtn.hidden = YES;

    self.dockRevisionBtn = makeDockButton(
        L(@"重开新版", @"Reopen"), self, @selector(reviewFileMenu:),
        [NSColor colorWithRed:0.063 green:0.725 blue:0.506 alpha:0.18],
        [NSColor colorWithRed:0.063 green:0.725 blue:0.506 alpha:0.30],
        [NSColor colorWithRed:0.431 green:0.906 blue:0.718 alpha:1.0]);
    self.dockRevisionBtn.borderColor = [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:0.34];
    self.dockRevisionBtn.symbolName = @"arrow.clockwise";
    self.dockRevisionBtn.hidden = YES;

    self.dockExitReviewBtn = makeDockButton(
        L(@"退出审阅", @"Exit"), self, @selector(exitReviewMode:),
        [NSColor colorWithWhite:1.0 alpha:0.08],
        [NSColor colorWithWhite:1.0 alpha:0.18],
        [NSColor colorWithWhite:0.86 alpha:1.0]);
    self.dockExitReviewBtn.symbolName = @"xmark.circle";
    self.dockExitReviewBtn.hidden = YES;

    self.dockPermLabel = [NSTextField labelWithString:L(@"未开启录屏权限", @"Screen access off")];
    self.dockPermLabel.font = [NSFont systemFontOfSize:11.0 weight:NSFontWeightMedium];
    self.dockPermLabel.textColor = [NSColor colorWithRed:0.988 green:0.827 blue:0.302 alpha:1.0];
    self.dockPermLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    self.dockPermLabel.usesSingleLineMode = YES;
    self.dockPermLabel.hidden = YES;

    self.dockPermGrantBtn = makeDockButton(
        L(@"开启权限", @"Grant"), self, @selector(openScreenSettingsFromDock:),
        [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:0.26],
        [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:0.42],
        [NSColor colorWithRed:0.996 green:0.941 blue:0.541 alpha:1.0]);
    self.dockPermGrantBtn.symbolName = @"lock.open.fill";
    self.dockPermGrantBtn.hidden = YES;

    [pill addSubview:self.dockPickBtn];
    [pill addSubview:self.dockRecBtn];
    [pill addSubview:self.dockQueueBtn];
    [pill addSubview:self.dockSendBtn];
    [pill addSubview:self.dockVerifyBtn];
    [pill addSubview:self.dockCloseBtn];
    [pill addSubview:self.dockReviewTitle];
    [pill addSubview:self.dockReviewAgentBtn];
    [pill addSubview:self.dockRevisionBtn];
    [pill addSubview:self.dockExitReviewBtn];
    [pill addSubview:self.dockPermLabel];
    [pill addSubview:self.dockPermGrantBtn];
    [self layoutFloatingDock];
}

- (void)handleReviewContextNotification:(NSNotification *)note {
    [self refreshActiveReview:nil];
}

- (void)ensureReviewPollTimer {
    if (self.reviewPollTimer)
        return;
    self.reviewPollTimer = [NSTimer scheduledTimerWithTimeInterval:3.0
                                                            target:self
                                                          selector:@selector(pollActiveReview)
                                                          userInfo:nil
                                                           repeats:YES];
}

- (void)pollActiveReview {
    if (!self.activeReview && !self.hasUnverifiedDesktopBatch) {
        [self.reviewPollTimer invalidate];
        self.reviewPollTimer = nil;
        return;
    }
    if (self.busy || self.sending || self.recSession)
        return;
    [self refreshActiveReview:nil];
}

- (void)refreshActiveReview:(id)sender {
    NSUInteger generation = ++self.reviewGeneration;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"active_review"}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (generation != self.reviewGeneration || !reply || reply[@"error"])
            return;
        NSDictionary *active =
            [reply[@"active"] isKindOfClass:NSDictionary.class] ? reply[@"active"] : nil;
        [self applyActiveReviewState:active];
      });
    });
}

- (void)applyActiveReviewState:(NSDictionary *)active {
    if (!active || ![active[@"review_id"] length]) {
        if (self.activeReview) {
            self.activeReview = nil;
            self.reviewHasNewRevision = NO;
            [self layoutFloatingDock];
            [self syncFloatingDock];
        }
        return;
    }
    NSString *rid = active[@"review_id"];
    NSInteger ver = MAX(1, [active[@"version"] integerValue]);
    double revAt = [active[@"revision_at"] doubleValue];
    BOOL isNewReview = ![rid isEqualToString:self.lastSeenReviewId];
    BOOL isNewRevision =
        !isNewReview &&
        ((ver > self.lastSeenReviewVersion) ||
         (revAt > self.lastSeenRevisionAt + 0.01 && ver >= self.lastSeenReviewVersion));

    self.activeReview = active;
    if (isNewReview) {
        self.lastSeenReviewId = rid;
        self.lastSeenReviewVersion = ver;
        self.lastSeenRevisionAt = revAt;
        self.reviewHasNewRevision = (revAt > 0 && ver > 1);
        self.dockDismissed = NO;
    } else if (isNewRevision) {
        self.lastSeenReviewVersion = ver;
        self.lastSeenRevisionAt = revAt;
        self.reviewHasNewRevision = YES;
        self.dockDismissed = NO;
        arHaptic(NSHapticFeedbackPatternGeneric);
        [self showFloatingHudToast:L(@"✓ 已更新 · 可重开文件或点「待验收」",
                                     @"✓ Updated · Reopen or click Verify")];
    }
    NSDictionary *pend =
        [active[@"pending_verify_info"] isKindOfClass:NSDictionary.class]
            ? active[@"pending_verify_info"]
            : nil;
    if (pend) {
        if (isNewRevision || ![self.pendingVerifyInfo[@"id"] isEqual:pend[@"id"]] ||
            ![self.pendingVerifyInfo[@"comment_id"] isEqual:pend[@"comment_id"]] ||
            ![self.pendingVerifyInfo[@"completed_at"] ?: @0 isEqual:pend[@"completed_at"] ?: @0])
            self.verifyUnavailable = NO;
        self.pendingVerifyInfo = pend;
    } else if (self.pendingVerifyInfo) {
        self.pendingVerifyInfo = nil;
    }
    [self ensureReviewPollTimer];
    [self layoutFloatingDock];
    [self syncFloatingDock];
}

- (void)exitReviewMode:(id)sender {
    NSString *rid = [self currentReviewId];
    self.reviewGeneration++;
    self.activeReview = nil;
    self.reviewHasNewRevision = NO;
    self.lastSeenReviewId = nil;
    self.lastSeenReviewVersion = 0;
    self.lastSeenRevisionAt = 0;
    [self.reviewPollTimer invalidate];
    self.reviewPollTimer = nil;
    if (rid.length && [self.pendingVerifyInfo[@"id"] isEqualToString:rid])
        self.pendingVerifyInfo = nil;
    [self layoutFloatingDock];
    [self syncFloatingDock];
    if (rid.length) {
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
          [self bridge:@{@"client" : @"exit_review", @"id" : rid}];
        });
    }
}

- (void)reviewFileMenu:(id)sender {
    NSDictionary *state=self.activeReview, *policy=state[@"file_policy"];
    if (![state[@"kind"] isEqual:@"file"]) { [self reopenActiveDeliverable:nil]; return; }
    NSMenu *menu=[NSMenu new];
    BOOL restored=[policy[@"restored"] boolValue];
    NSMenuItem *open=[menu addItemWithTitle:restored ? L(@"打开已恢复的原稿",@"Open Restored Original") : L(@"打开最新交付物",@"Open Latest Delivery") action:@selector(reopenActiveDeliverable:) keyEquivalent:@""];
    open.target=self;
    if (self.pendingVerifyInfo && self.verifyUnavailable && [self.pendingVerifyInfo[@"id"] isEqual:state[@"review_id"]]) {
        NSMenuItem *resume=[menu addItemWithTitle:L(@"继续验收",@"Resume Review") action:@selector(triggerPendingVerify:) keyEquivalent:@""];
        resume.target=self;
    }
    [menu addItem:NSMenuItem.separatorItem];
    if (!policy) {
        NSMenuItem *choose=[menu addItemWithTitle:L(@"指定原稿…",@"Choose Original…") action:@selector(registerOriginalFile:) keyEquivalent:@""];
        choose.target=self;
        choose.representedObject=state;
        [menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0,0) inView:sender];
        return;
    }
    NSMutableArray *options=[NSMutableArray arrayWithObjects:
        @[@"keep",L(@"保留原稿",@"Keep Original")],@[@"auto",L(@"后续修订自动覆盖…",@"Replace on Future Revisions…")],nil];
    if (![policy[@"disk"] isEqual:state[@"version"]])
        [options addObject:@[@"apply",L(@"用本次修订覆盖原稿…",@"Apply This Revision…")]];
    if ([policy[@"previous"] integerValue] && !restored)
        [options addObject:@[@"restore",L(@"撤销上次覆盖…",@"Undo Last Replacement…")]];
    for (NSArray *pair in options) {
        NSMenuItem *it=[menu addItemWithTitle:pair[1] action:@selector(changeReviewFile:) keyEquivalent:@""];
        it.target=self;
        it.toolTip=policy[@"path"];
        it.representedObject=@{@"id":state[@"review_id"],@"version":state[@"version"],@"client":@"file_policy",@"action":pair[0],@"expected":policy};
        if ([pair[0] isEqual:([policy[@"auto"] boolValue] ? @"auto" : @"keep")]) it.state=NSControlStateValueOn;
    }
    [menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0,0) inView:sender];
}
- (void)registerOriginalFile:(NSMenuItem *)sender {
    NSDictionary *state=sender.representedObject;
    NSOpenPanel *panel=NSOpenPanel.openPanel;
    panel.canChooseDirectories=NO;
    panel.allowsMultipleSelection=NO;
    panel.message=L(@"选择与审阅记录内容相同的文件。此操作只登记原稿，不会覆盖。",@"Choose a file matching a reviewed version. This step does not replace it.");
    if ([panel runModal]!=NSModalResponseOK || !panel.URL.path.length) return;
    NSDictionary *req=@{@"client":@"register_file",@"id":state[@"review_id"],@"version":state[@"version"],@"path":panel.URL.path};
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:req];
        dispatch_async(dispatch_get_main_queue(),^{
            [self refreshActiveReview:nil];
            if (![reply[@"ok"] boolValue]) alert(L(@"无法登记原稿",@"Cannot set original"),reply[@"error"] ?: @"");
            else [self flashDockToast:L(@"已登记原稿 · 默认保留",@"Original selected · Keep original")];
        });
    });
}
- (void)changeReviewFile:(NSMenuItem *)sender {
    NSDictionary *req=sender.representedObject;
    if (![req[@"id"] isEqual:self.activeReview[@"review_id"]] || sender.state==NSControlStateValueOn) return;
    NSString *action=req[@"action"];
    if (![action isEqual:@"keep"]) {
        NSAlert *a=arMakeAlert();
        a.messageText=sender.title;
        a.informativeText=[NSString stringWithFormat:@"%@\n\n%@",req[@"expected"][@"path"],
            [action isEqual:@"restore"] ? L(@"恢复到上次覆盖之前的内容，并关闭自动覆盖。",@"Restore the previous contents and switch off automatic replacement.") :
            L(@"仅影响此文件。请先保存编辑。发现磁盘内容变化时会停止覆盖。清理审阅历史前可撤销上次覆盖。",@"Only this file is affected. Save edits first. Changes on disk block replacement. Undo is available until history is deleted.")];
        [a addButtonWithTitle:L(@"取消",@"Cancel")];
        [a addButtonWithTitle:L(@"确认",@"Confirm")];
        if ([a runModal]!=NSAlertSecondButtonReturn) return;
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:req];
        dispatch_async(dispatch_get_main_queue(),^{
            [self refreshActiveReview:nil];
            if (![reply[@"ok"] boolValue]) { alert(L(@"文件操作未完成",@"File action failed"),reply[@"error"] ?: @""); return; }
            if (![req[@"id"] isEqual:self.activeReview[@"review_id"]]) return;
            [self flashDockToast:[action isEqual:@"restore"] ? L(@"已恢复 · 自动覆盖已关闭",@"Restored · Auto replace off") :
                [action isEqual:@"apply"] ? L(@"已覆盖原稿",@"Revision applied") : L(@"已保存文件设置",@"File preference saved")];
        });
    });
}
- (void)reopenActiveDeliverable:(id)sender {
    NSString *rid = [self currentReviewId];
    if (!rid.length)
        return;
    [self openReviewFile:rid version:nil];
}
- (void)openReviewFile:(NSString *)rid version:(NSNumber *)version {
    NSMutableDictionary *request=[@{@"client":@"reopen_review", @"id":rid} mutableCopy];
    if (version) request[@"version"]=version;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:request];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (!reply || reply[@"error"]) {
            alert(L(@"无法重新打开交付物", @"Could not reopen deliverable"),
                  reply[@"error"] ?: L(@"请检查文件是否仍存在。", @"Check that the file still exists."));
            return;
        }
        if ([[self currentReviewId] isEqual:rid] && [reply[@"version"] isEqual:self.activeReview[@"version"]]) {
            self.reviewHasNewRevision=NO;
            [self layoutFloatingDock];
        }
        [self flashDockToast:[reply[@"snapshot_only"] boolValue] ?
            L(@"仅打开修订快照 · 可在文件菜单应用修订", @"Snapshot only · Apply revision in File") :
            L(@"✓ 已重新打开", @"✓ Reopened")];
      });
    });
}

- (void)openScreenSettingsFromDock:(id)sender {
    [self openScreenSettings:sender];
}

- (void)layoutFloatingDock {
    if (!self.dockPanel)
        return;
    BOOL recording = self.recSession != nil;
    BOOL inReview = self.activeReview != nil && !recording;
    BOOL showPermRow = inReview && ![self hasScreenPermissionForDock];
    NSArray *matchedQ = [self matchingQueue:YES];
    NSUInteger qCount = inReview ? matchedQ.count : self.queue.count;

    CGFloat actionH = 38.0;
    CGFloat permH = showPermRow ? 28.0 : 0.0;
    CGFloat headerH = inReview ? 30.0 : 0.0;
    CGFloat totalH = actionH + permH + headerH;

    if ([self.dockPanel.contentView isKindOfClass:ARDockCapsuleView.class]) {
        ARDockCapsuleView *cap = (ARDockCapsuleView *)self.dockPanel.contentView;
        cap.recordingGlow = recording;
        cap.reviewMode = inReview;
        cap.revisionHighlight = inReview && self.reviewHasNewRevision;
        cap.topDividerY = inReview ? actionH : 0.0;
        cap.permDividerY = showPermRow ? (actionH + permH) : 0.0;
        [cap setNeedsDisplay:YES];
    }

    self.grip.frame = NSMakeRect(0, 0, 25, actionH);
    CGFloat x = 25;
    if (!recording) {
        self.dockPickBtn.hidden = NO;
        if (self.continuousAnnotating) {
            self.dockPickBtn.pillTitle = L(@"完成批注", @"Done");
            self.dockPickBtn.symbolName = @"checkmark.circle.fill";
            self.dockPickBtn.symbolColor = NSColor.whiteColor;
            self.dockPickBtn.fillColor = [NSColor colorWithRed:0.145 green:0.435 blue:0.965 alpha:1.0];
            self.dockPickBtn.hoverColor = [NSColor colorWithRed:0.114 green:0.345 blue:0.865 alpha:1.0];
            self.dockPickBtn.borderColor = [NSColor colorWithRed:0.576 green:0.773 blue:0.992 alpha:0.65];
        } else {
            self.dockPickBtn.pillTitle = L(@"批注", @"Annotate");
            self.dockPickBtn.symbolName = @"viewfinder";
            self.dockPickBtn.symbolColor = [NSColor colorWithRed:0.490 green:0.827 blue:0.988 alpha:1.0];
            self.dockPickBtn.fillColor = [NSColor colorWithWhite:1.0 alpha:0.09];
            self.dockPickBtn.hoverColor = [NSColor colorWithWhite:1.0 alpha:0.17];
            self.dockPickBtn.borderColor = nil;
        }
        CGFloat pickW = MAX(arUseEnglish() ? 88.0 : 68.0, [self.dockPickBtn fittingWidth]);
        self.dockPickBtn.frame = NSMakeRect(x, 6, pickW, 26);
        [self.dockPickBtn setNeedsDisplay:YES];
        x += pickW + 4;
    } else {
        self.dockPickBtn.hidden = YES;
    }

    if (recording) {
        NSInteger elapsed =
            self.recStartDate
                ? (NSInteger)[[NSDate date] timeIntervalSinceDate:self.recStartDate]
                : 0;
        NSInteger remaining = MAX(0, 60 - elapsed);
        self.dockRecBtn.pillTitle =
            remaining <= 10
                ? [NSString stringWithFormat:L(@"停止 %@ (余%lds)", @"Stop %@ (%lds)"),
                                             formatDurationSec(elapsed), (long)remaining]
                : [NSString stringWithFormat:L(@"停止 %@", @"Stop %@"),
                                             formatDurationSec(elapsed)];
        self.dockRecBtn.symbolName = @"stop.fill";
        self.dockRecBtn.symbolColor = NSColor.whiteColor;
        self.dockRecBtn.isMonospace = YES;
        self.dockRecBtn.fillColor = [NSColor colorWithRed:0.863 green:0.149 blue:0.149 alpha:1.0];
        self.dockRecBtn.hoverColor = [NSColor colorWithRed:0.725 green:0.110 blue:0.110 alpha:1.0];
        self.dockRecBtn.textColor = NSColor.whiteColor;
        CGFloat recW = remaining <= 10 ? 148 : 102;
        self.dockRecBtn.frame = NSMakeRect(x, 6, recW, 26);
        [self.dockRecBtn setNeedsDisplay:YES];
        x += recW + 4;
    } else {
        self.dockRecBtn.pillTitle = L(@"录制", @"Record");
        self.dockRecBtn.symbolName = @"record.circle.fill";
        self.dockRecBtn.symbolColor = [NSColor colorWithRed:1.0 green:0.345 blue:0.365 alpha:1.0];
        self.dockRecBtn.isMonospace = NO;
        self.dockRecBtn.fillColor = [NSColor colorWithWhite:1.0 alpha:0.09];
        self.dockRecBtn.hoverColor = [NSColor colorWithWhite:1.0 alpha:0.17];
        self.dockRecBtn.textColor = [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0];
        CGFloat rW = arUseEnglish() ? 78 : 64;
        self.dockRecBtn.frame = NSMakeRect(x, 6, rW, 26);
        [self.dockRecBtn setNeedsDisplay:YES];
        x += rW + 4;
    }

    if (inReview && qCount > 0) {
        self.dockQueueBtn.hidden = NO;
        self.dockQueueBtn.pillTitle = L(@"队列", @"Queue");
        CGFloat qw = MAX(68.0, [self.dockQueueBtn fittingWidth]);
        self.dockQueueBtn.frame = NSMakeRect(x, 6, qw, 26);
        [self.dockQueueBtn setNeedsDisplay:YES];
        x += qw + 4;
    } else {
        self.dockQueueBtn.hidden = YES;
    }

    if (qCount > 0 && !recording) {
        self.dockSendBtn.hidden = NO;
        self.dockSendBtn.enabled = !self.sending;
        self.dockSendBtn.fillColor = [NSColor colorWithRed:0.145 green:0.435 blue:0.965 alpha:1.0];
        self.dockSendBtn.hoverColor = [NSColor colorWithRed:0.114 green:0.345 blue:0.865 alpha:1.0];
        self.dockSendBtn.symbolName = @"paperplane.fill";
        self.dockSendBtn.symbolColor = NSColor.whiteColor;
        self.dockSendBtn.pillTitle =
            self.sending ? L(@"发送中…", @"Sending…")
                         : [NSString stringWithFormat:L(@"发送 (%lu)", @"Send (%lu)"),
                                                      (unsigned long)qCount];
        self.dockSendBtn.frame = NSMakeRect(x, 6, 88, 26);
        [self.dockSendBtn setNeedsDisplay:YES];
        x += 92;
    } else if (self.dockToast.length && !recording) {
        self.dockSendBtn.hidden = NO;
        self.dockSendBtn.enabled = NO;
        self.dockSendBtn.fillColor = [NSColor colorWithRed:0.063 green:0.651 blue:0.325 alpha:1.0];
        self.dockSendBtn.hoverColor = self.dockSendBtn.fillColor;
        self.dockSendBtn.symbolName = @"checkmark.circle.fill";
        self.dockSendBtn.symbolColor = NSColor.whiteColor;
        NSString *toastClean = self.dockToast;
        if ([toastClean hasPrefix:@"✓ "])
            toastClean = [toastClean substringFromIndex:2];
        self.dockSendBtn.pillTitle = toastClean;
        NSFont *tf = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
        CGFloat tw = MIN(288, MAX(88, ceil([toastClean sizeWithAttributes:@{NSFontAttributeName : tf}].width) + 38));
        self.dockSendBtn.frame = NSMakeRect(x, 6, tw, 26);
        [self.dockSendBtn setNeedsDisplay:YES];
        x += tw + 4;
    } else {
        self.dockSendBtn.hidden = YES;
    }

    NSInteger pendingCount = [self.pendingVerifyInfo[@"count"] integerValue];
    // Older servers return one pending item without a count. An empty
    // placeholder must still stay hidden, while a real comment remains visible.
    if (pendingCount <= 0 && [self.pendingVerifyInfo[@"comment_id"] length])
        pendingCount = 1;
    if (self.pendingVerifyInfo && pendingCount > 0 && !self.verifyUnavailable && !recording) {
        self.dockVerifyBtn.hidden = NO;
        NSInteger count=pendingCount;
        self.dockVerifyBtn.pillTitle = count>1 ? [NSString stringWithFormat:L(@"待验收 %ld",@"Verify %ld"),(long)count] : L(@"待验收", @"Verify");
        CGFloat vw = MAX(arUseEnglish() ? 72 : 76,[self.dockVerifyBtn fittingWidth]);
        self.dockVerifyBtn.frame = NSMakeRect(x, 6, vw, 26);
        self.dockVerifyBtn.toolTip = L(@"查看待验收意见，可多选通过或单独核对",
                                       @"Review comments individually or approve a selection");
        [self.dockVerifyBtn setNeedsDisplay:YES];
        x += vw + 4;
    } else {
        self.dockVerifyBtn.hidden = YES;
    }
    if (self.verifyMenuItem)
        self.verifyMenuItem.hidden = (self.pendingVerifyInfo == nil || pendingCount <= 0);

    self.dockCloseBtn.hidden = recording;
    if (!recording) {
        self.dockCloseBtn.symbolName = inReview ? @"chevron.down" : @"xmark";
        self.dockCloseBtn.toolTip = inReview ? L(@"暂时收起悬浮条", @"Hide floating dock")
                                             : L(@"隐藏悬浮条", @"Hide dock");
        self.dockCloseBtn.frame = NSMakeRect(x, 6, 24, 26);
        [self.dockCloseBtn setNeedsDisplay:YES];
        x += 30;
    } else {
        x += 6;
    }

    CGFloat actionW = x;
    CGFloat headerNeedW = 0.0;
    CGFloat permNeedW = 0.0;
    NSFont *pillFont = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    NSFont *smallFont = [NSFont systemFontOfSize:11.0 weight:NSFontWeightMedium];

    if (inReview) {
        NSString *rName = self.activeReview[@"name"] ?: L(@"交付物", @"Deliverable");
        NSInteger rVer = MAX(1, [self.activeReview[@"version"] integerValue]);
        NSString *titleText = [NSString stringWithFormat:@"● %@", rName];
        NSMutableAttributedString *attrTitle = [[NSMutableAttributedString alloc]
            initWithString:titleText
                attributes:@{
                    NSFontAttributeName : pillFont,
                    NSForegroundColorAttributeName :
                        [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0],
                }];
        NSColor *dotColor = self.reviewHasNewRevision
                                ? [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]
                                : [NSColor colorWithRed:0.376 green:0.647 blue:0.980 alpha:1.0];
        [attrTitle addAttribute:NSForegroundColorAttributeName value:dotColor range:NSMakeRange(0, 1)];
        self.dockReviewTitle.attributedStringValue = attrTitle;
        NSString *fullRef = [self.activeReview[@"deliverable_path"] length]
                                ? self.activeReview[@"deliverable_path"]
                                : (self.activeReview[@"deliverable_url"] ?: rName);
        self.dockReviewTitle.toolTip = fullRef;

        NSString *agentLabel =
            [self.activeReview[@"agent_label"] length]
                ? self.activeReview[@"agent_label"]
                : ([self.activeReview[@"linked"] boolValue] ? L(@"已绑定会话", @"Linked")
                                                            : L(@"仅复制", @"Copy only"));
        self.dockReviewAgentBtn.pillTitle = agentLabel;
        self.dockReviewAgentBtn.toolTip =
            [NSString stringWithFormat:L(@"当前审阅绑定的来源会话：%@", @"Bound source session: %@"),
                                       agentLabel];
        CGFloat agentW = MIN(176.0, MAX(74.0, [self.dockReviewAgentBtn fittingWidth]));

        BOOL showRevBtn = [self.activeReview[@"kind"] isEqual:@"file"] || self.reviewHasNewRevision || (rVer > 1 && [self.activeReview[@"revision_at"] doubleValue] > 0);
        CGFloat revW = 0.0;
        if (showRevBtn) {
            NSString *revTitle =
                self.reviewHasNewRevision
                    ? L(@"已更新 · 重开", @"Updated · Reopen")
                    : L(@"重开最新版", @"Reopen Latest");
            NSDictionary *fp=self.activeReview[@"file_policy"];
            if ([self.activeReview[@"kind"] isEqual:@"file"]) {
                revTitle=[fp[@"restored"] boolValue] ? L(@"已恢复",@"Restored") :
                         [fp[@"auto"] boolValue] ? L(@"自动覆盖",@"Auto Replace") :
                         self.reviewHasNewRevision ? L(@"已更新",@"Updated") : L(@"文件",@"File");
                self.dockRevisionBtn.symbolName = @"chevron.down";
                self.dockRevisionBtn.symbolTrailing = YES;
            } else {
                self.dockRevisionBtn.symbolName = @"arrow.clockwise";
                self.dockRevisionBtn.symbolTrailing = NO;
            }
            self.dockRevisionBtn.toolTip=fp[@"path"];
            self.dockRevisionBtn.pillTitle = revTitle;
            revW = [self.dockRevisionBtn fittingWidth];
        }
        NSString *exitTitle = L(@"退出审阅", @"Exit");
        self.dockExitReviewBtn.pillTitle = exitTitle;
        CGFloat exitW = [self.dockExitReviewBtn fittingWidth];

        CGFloat titleMinW = MIN(190.0, MAX(120.0, ceil([titleText sizeWithAttributes:@{NSFontAttributeName : pillFont}].width) + 10.0));
        headerNeedW = 12.0 + titleMinW + 10.0 + (showRevBtn ? (revW + 6.0) : 0.0) + agentW + 6.0 + exitW + 10.0;

        if (showPermRow) {
            NSString *permText = L(@"未开启录屏权限", @"Screen access off");
            self.dockPermLabel.stringValue = permText;
            NSString *grantText = L(@"开启权限", @"Grant");
            self.dockPermGrantBtn.pillTitle = grantText;
            CGFloat lblW = ceil([permText sizeWithAttributes:@{NSFontAttributeName : smallFont}].width) + 10.0;
            CGFloat grantW = [self.dockPermGrantBtn fittingWidth];
            permNeedW = 12.0 + lblW + 10.0 + grantW + 10.0;
        }
    }

    CGFloat finalW = MAX(actionW, MAX(headerNeedW, permNeedW));

    // Anchor right-side primary CTAs (Verify / Send) + hide button cleanly when dock widens.
    if (!recording && finalW > actionW) {
        CGFloat rightX = finalW - 8.0;
        rightX -= 24.0;
        self.dockCloseBtn.frame = NSMakeRect(rightX, 6, 24, 26);
        rightX -= 6.0;
        if (!self.dockVerifyBtn.hidden) {
            CGFloat vw = self.dockVerifyBtn.frame.size.width;
            rightX -= vw;
            self.dockVerifyBtn.frame = NSMakeRect(rightX, 6, vw, 26);
            rightX -= 5.0;
        }
        if (!self.dockSendBtn.hidden) {
            CGFloat sw = self.dockSendBtn.frame.size.width;
            rightX -= sw;
            self.dockSendBtn.frame = NSMakeRect(rightX, 6, sw, 26);
            rightX -= 5.0;
        }
    }

    if (inReview) {
        CGFloat headerY = actionH + permH;
        NSInteger rVer = MAX(1, [self.activeReview[@"version"] integerValue]);
        BOOL showRevBtn = [self.activeReview[@"kind"] isEqual:@"file"] || self.reviewHasNewRevision || (rVer > 1 && [self.activeReview[@"revision_at"] doubleValue] > 0);
        CGFloat exitW = [self.dockExitReviewBtn fittingWidth];
        CGFloat agentW = MIN(176.0, MAX(74.0, [self.dockReviewAgentBtn fittingWidth]));
        CGFloat rx = finalW - 10.0;

        rx -= exitW;
        self.dockExitReviewBtn.hidden = NO;
        self.dockExitReviewBtn.frame = NSMakeRect(rx, headerY + 4, exitW, 22);
        [self.dockExitReviewBtn setNeedsDisplay:YES];
        rx -= 6.0;

        rx -= agentW;
        self.dockReviewAgentBtn.hidden = NO;
        self.dockReviewAgentBtn.frame = NSMakeRect(rx, headerY + 4, agentW, 22);
        [self.dockReviewAgentBtn setNeedsDisplay:YES];
        rx -= 6.0;

        if (showRevBtn) {
            CGFloat revW = [self.dockRevisionBtn fittingWidth];
            rx -= revW;
            self.dockRevisionBtn.hidden = NO;
            self.dockRevisionBtn.frame = NSMakeRect(rx, headerY + 4, revW, 22);
            [self.dockRevisionBtn setNeedsDisplay:YES];
            rx -= 6.0;
        } else {
            self.dockRevisionBtn.hidden = YES;
        }

        self.dockReviewTitle.hidden = NO;
        self.dockReviewTitle.frame = NSMakeRect(12.0, headerY + 7, MAX(80.0, rx - 14.0), 16);
    } else {
        self.dockReviewTitle.hidden = YES;
        self.dockReviewAgentBtn.hidden = YES;
        self.dockRevisionBtn.hidden = YES;
        self.dockExitReviewBtn.hidden = YES;
    }

    if (showPermRow) {
        CGFloat py = actionH;
        CGFloat grantW = [self.dockPermGrantBtn fittingWidth];
        CGFloat px = finalW - 10.0;
        px -= grantW;
        self.dockPermGrantBtn.hidden = NO;
        self.dockPermGrantBtn.frame = NSMakeRect(px, py + 3, grantW, 22);
        [self.dockPermGrantBtn setNeedsDisplay:YES];
        px -= 8.0;

        self.dockPermLabel.hidden = NO;
        self.dockPermLabel.frame = NSMakeRect(12.0, py + 6, MAX(60.0, px - 12.0), 16);
    } else {
        self.dockPermLabel.hidden = YES;
        self.dockPermGrantBtn.hidden = YES;
    }

    NSRect frame = self.dockPanel.frame;
    if (fabs(frame.size.width - finalW) > 0.5 || fabs(frame.size.height - totalH) > 0.5) {
        BOOL hasPos = frame.size.width > 1.0 && self.dockPanel.isVisible;
        CGFloat rightEdge = NSMaxX(frame);
        frame.size.width = finalW;
        frame.size.height = totalH;
        if (hasPos) {
            frame.origin.x = rightEdge - finalW;
            NSScreen *sc = self.dockPanel.screen ?: NSScreen.mainScreen ?: NSScreen.screens.firstObject;
            if (sc) {
                NSRect vis = sc.visibleFrame;
                frame.origin.x = MAX(vis.origin.x + 12, MIN(frame.origin.x, NSMaxX(vis) - finalW - 12));
                frame.origin.y = MAX(vis.origin.y + 12, MIN(frame.origin.y, NSMaxY(vis) - totalH - 12));
            }
        }
        [self.dockPanel setFrame:frame display:YES];
        self.dockPanel.contentView.frame = NSMakeRect(0, 0, finalW, totalH);
    }
}

- (void)resetPlacement:(id)sender {
    [NSUserDefaults.standardUserDefaults removeObjectForKey:DockPlacement];
    self.dockDismissed = NO;
    self.dockEnabled = YES;
    [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"ARDockEnabled"];
    [self refreshPermissionMenu];
    if (self.showingSettings)
        [self general:nil];
    [self syncFloatingDock];
}

- (void)workspaceAppChanged:(NSNotification *)note {
    NSRunningApplication *app = note.userInfo[NSWorkspaceApplicationKey];
    if (app && ![app.bundleIdentifier isEqualToString:@"local.agentreview.desktop"]) {
        self.lastTargetApp = app;
    }
    [self syncFloatingDock];
}

- (void)syncFloatingDock {
    if (!self.dockPanel)
        return;
    if(self.grip.dragging)return;
    [self layoutFloatingDock];
    if (self.busy || (self.client.isKeyWindow && !self.recSession)) {
        [self.dockPanel orderOut:nil];
        return;
    }

    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (front && ![front.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        self.lastTargetApp = front;
    NSRunningApplication *target = self.lastTargetApp ?: front;

    BOOL recording = self.recSession != nil;
    BOOL hasQueue = self.queue.count > 0;
    NSInteger dockPendingCount = [self.pendingVerifyInfo[@"count"] integerValue];
    if (dockPendingCount <= 0 && [self.pendingVerifyInfo[@"comment_id"] length])
        dockPendingCount = 1;
    BOOL hasVerify = dockPendingCount > 0 && !self.verifyUnavailable;
    BOOL inReview = self.activeReview != nil || self.continuousAnnotating || self.recPrepActive;
    BOOL autoShow = self.dockEnabled && !self.dockDismissed && isDockAllowedApp(target);
    if (!recording && !hasQueue && !hasVerify && !inReview && !self.dockToast.length && !autoShow) {
        [self.dockPanel orderOut:nil];
        return;
    }
    if (self.dockDismissed && !recording && !hasQueue && !hasVerify && !inReview) {
        [self.dockPanel orderOut:nil];
        return;
    }

    NSScreen *screen = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSRect vis = screen.visibleFrame;
    CGFloat w = self.dockPanel.frame.size.width;
    CGFloat h = self.dockPanel.frame.size.height;
    NSPoint origin = NSMakePoint(NSMaxX(vis) - w - 18, vis.origin.y + 18);

    NSDictionary *pos = [NSUserDefaults.standardUserDefaults dictionaryForKey:DockPlacement];
    if (pos) {
        for (NSScreen *s in NSScreen.screens)
            if ([s.deviceDescription[@"NSScreenNumber"] isEqual:pos[@"display"]])
                vis = s.visibleFrame;
        origin = dockPosition(vis, self.dockPanel.frame.size, [pos[@"x"] doubleValue],
                              [pos[@"y"] doubleValue]);
    }
    // Anchor cleanly to the focused window's bottom-right corner asynchronously so AX IPC never
    // blocks the AppKit main runloop.
    if (!pos && AXIsProcessTrusted() && target && !target.terminated) {
        if (!self.dockPanel.isVisible) {
            origin.x = MAX(vis.origin.x + 12, MIN(origin.x, NSMaxX(vis) - w - 12));
            origin.y = MAX(vis.origin.y + 12, MIN(origin.y, NSMaxY(vis) - h - 12));
            [self.dockPanel setFrameOrigin:origin];
            [self.dockPanel orderFrontRegardless];
        }
        if (!self.axFetchInFlight && self.axQueue) {
            self.axFetchInFlight = YES;
            pid_t targetPid = target.processIdentifier;
            dispatch_async(self.axQueue, ^{
              AXUIElementRef appEl = AXUIElementCreateApplication(targetPid);
              id win = axAttr(appEl, kAXFocusedWindowAttribute);
              CFRelease(appEl);
              BOOL isFullscreen =
                  win && [axAttr((__bridge AXUIElementRef)win, CFSTR("AXFullScreen")) boolValue];
              NSRect winQ = NSZeroRect;
              BOOL hasRect = !isFullscreen && win && axRect((__bridge AXUIElementRef)win, &winQ) &&
                             winQ.size.width > 300 && winQ.size.height > 200;
              dispatch_async(dispatch_get_main_queue(), ^{
                self.axFetchInFlight = NO;
                if (isFullscreen && !self.recSession && !self.queue.count && !self.pendingVerifyInfo && !self.activeReview) {
                    [self.dockPanel orderOut:nil];
                    return;
                }
                if (!hasRect || self.busy || self.grip.dragging || !self.dockPanel ||
                    !self.dockPanel.isVisible)
                    return;
                if ([NSUserDefaults.standardUserDefaults dictionaryForKey:DockPlacement])
                    return;
                NSRunningApplication *curTarget =
                    self.lastTargetApp ?: NSWorkspace.sharedWorkspace.frontmostApplication;
                if (!curTarget || curTarget.processIdentifier != targetPid)
                    return;
                CGFloat primaryTop = NSMaxY(NSScreen.screens.firstObject.frame);
                NSRect winAppKit = NSMakeRect(winQ.origin.x, primaryTop - NSMaxY(winQ),
                                              winQ.size.width, winQ.size.height);
                CGFloat dw = self.dockPanel.frame.size.width;
                CGFloat dh = self.dockPanel.frame.size.height;
                NSPoint corner = NSMakePoint(NSMaxX(winAppKit) - 24, winAppKit.origin.y + 24);
                NSPoint nextOrigin = NSMakePoint(NSMaxX(winAppKit) - dw - 16, winAppKit.origin.y + 16);
                NSScreen *best = nil;
                CGFloat bestArea = -1;
                for (NSScreen *s in NSScreen.screens) {
                    if (NSPointInRect(corner, s.frame)) {
                        best = s;
                        break;
                    }
                    NSRect inter = NSIntersectionRect(s.frame, winAppKit);
                    CGFloat area = inter.size.width * inter.size.height;
                    if (area > bestArea) {
                        bestArea = area;
                        best = s;
                    }
                }
                NSRect bestVis = best ? best.visibleFrame : (NSScreen.mainScreen ?: NSScreen.screens.firstObject).visibleFrame;
                nextOrigin.x = MAX(bestVis.origin.x + 12, MIN(nextOrigin.x, NSMaxX(bestVis) - dw - 12));
                nextOrigin.y = MAX(bestVis.origin.y + 12, MIN(nextOrigin.y, NSMaxY(bestVis) - dh - 12));
                NSPoint cur = self.dockPanel.frame.origin;
                if (fabs(cur.x - nextOrigin.x) > 0.5 || fabs(cur.y - nextOrigin.y) > 0.5)
                    [self.dockPanel setFrameOrigin:nextOrigin];
              });
            });
        }
        return;
    }

    origin.x = MAX(vis.origin.x + 12, MIN(origin.x, NSMaxX(vis) - w - 12));
    origin.y = MAX(vis.origin.y + 12, MIN(origin.y, NSMaxY(vis) - h - 12));
    NSPoint cur = self.dockPanel.frame.origin;
    if (fabs(cur.x - origin.x) > 0.5 || fabs(cur.y - origin.y) > 0.5)
        [self.dockPanel setFrameOrigin:origin];
    if (!self.dockPanel.isVisible)
        [self.dockPanel orderFrontRegardless];
}

- (void)snoozeDock:(id)sender {
    if (self.recSession) {
        [self stopRecording];
        return;
    }
    self.dockDismissed = YES;
    [self.dockPanel orderOut:nil];
}

- (void)toggleDockEnabled:(id)sender {
    if (self.dockDismissed) {
        self.dockDismissed = NO;
        self.dockEnabled = YES;
    } else {
        self.dockEnabled = !self.dockEnabled;
    }
    [NSUserDefaults.standardUserDefaults setBool:self.dockEnabled forKey:@"ARDockEnabled"];
    [self refreshPermissionMenu];
    if (self.showingSettings)
        [self general:nil];
    [self syncFloatingDock];
}

- (void)menuWillOpen:(NSMenu *)menu {
    [self refreshPermissionMenu];
}

- (void)hideDockForCurrentApp:(id)sender {
    NSRunningApplication *app = self.lastTargetApp ?: NSWorkspace.sharedWorkspace.frontmostApplication;
    NSString *bid = app.bundleIdentifier;
    if (bid.length && ![bid isEqualToString:@"local.agentreview.desktop"]) {
        arHideDockForBundleId(bid);
        [self syncFloatingDock];
        if (self.showingSettings)
            [self general:nil];
    }
}

- (void)clearHiddenDockApps:(id)sender {
    arClearHiddenDockApps();
    if (self.showingSettings)
        [self general:nil];
    [self syncFloatingDock];
}

- (void)rebuildRecentReceiversMenu:(NSMenu *)sub forCompose:(BOOL)forCompose {
    [sub removeAllItems];
    NSArray<NSDictionary *> *recents = getenv("AR_MANUAL_ONLY") ? @[] : arLoadRecentReceivers();
    SEL act = forCompose ? @selector(pickComposeReceiver:) : @selector(quickSwitchReceiver:);
    NSUInteger addedCount = 0;
    for (NSDictionary *rec in recents) {
        NSString *lbl = rec[@"label"] ?: @"";
        NSString *tgt = rec[@"target"] ?: @"";
        NSString *ag = rec[@"agent"] ?: @"";
        if (!lbl.length || !tgt.length || [ag hasPrefix:@"online:"] || [tgt hasPrefix:@"online:"])
            continue;
        NSMenuItem *mi = [[NSMenuItem alloc] initWithTitle:lbl action:act keyEquivalent:@""];
        mi.target = self;
        mi.representedObject = rec;
        mi.state = [tgt isEqual:self.target] ? NSControlStateValueOn : NSControlStateValueOff;
        [sub addItem:mi];
        addedCount++;
    }
    if (addedCount > 0)
        [sub addItem:NSMenuItem.separatorItem];
    NSMenuItem *manual = [[NSMenuItem alloc]
        initWithTitle:L(@"手动复制 (Markdown)", @"Manual Copy (Markdown)")
               action:act
        keyEquivalent:@""];
    manual.target = self;
    manual.representedObject = @{@"target" : @"", @"label" : L(@"手动复制", @"Copy MD"), @"agent" : @"manual"};
    manual.state = self.target.length == 0 ? NSControlStateValueOn : NSControlStateValueOff;
    [sub addItem:manual];
    if (forCompose && !getenv("AR_MANUAL_ONLY")) {
        [sub addItem:NSMenuItem.separatorItem];
        NSMenuItem *openAll = [[NSMenuItem alloc]
            initWithTitle:L(@"打开全部会话…", @"Browse All Chats…")
                   action:@selector(openClientFromCompose:)
            keyEquivalent:@""];
        openAll.target = self;
        [sub addItem:openAll];
    }
}

// Menu history is a suggestion, not an active binding. A stale menu item
// must never replace the current receiver before the backend acknowledges it.
- (void)applyQuickReceiverDict:(NSDictionary *)rec {
    if (self.sending || self.binding || getenv("AR_MANUAL_ONLY") || ![rec[@"target"] isKindOfClass:NSString.class]) return;
    NSString *expected=rec[@"target"];
    NSString *previous=[self currentDestination];
    NSString *oldTitle=self.composeReceiverBtn.title;
    NSUInteger generation=++self.receiverGeneration;
    self.binding=YES;
    self.loadID++;
    self.composeReceiverBtn.enabled=NO;
    self.composeReceiverBtn.title=L(@"切换中…",@"Switching…");
    self.composeSendBtn.enabled=NO;
    self.composeQueueBtn.enabled=NO;
    self.composeMdBtn.enabled=NO;
    if (self.queueWindow.isVisible) [self redrawQueueWindow];
    NSDictionary *payload=@{@"client":@"bind_recent",@"target":expected,@"folder":rec[@"folder"] ?: @""};
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:payload];
        CFRunLoopPerformBlock(CFRunLoopGetMain(),(__bridge CFArrayRef)@[NSModalPanelRunLoopMode,NSDefaultRunLoopMode],^{
            if (generation!=self.receiverGeneration) return;
            self.binding=NO;
            self.composeReceiverBtn.enabled=YES;
            self.composeSendBtn.enabled=YES;
            self.composeQueueBtn.enabled=YES;
            self.composeMdBtn.enabled=YES;
            if (![reply[@"target"] isEqual:expected] || ![reply[@"label"] length]) {
                if (oldTitle) self.composeReceiverBtn.title=oldTitle;
                NSString *failure=[NSString stringWithFormat:L(@"切换失败，仍为 %@。%@",@"Still using %@. %@"),
                    self.label ?: L(@"手动复制",@"Manual copy"),reply[@"error"] ?: L(@"请重新选择会话",@"Select the chat again.")];
                if (self.composeValLabel.window.isVisible) {
                    self.composeValLabel.stringValue=failure;
                    self.composeValLabel.toolTip=failure;
                } else {
                    [self showFloatingHudToast:failure];
                }
                if (self.queueWindow.isVisible) [self redrawQueueWindow];
                return;
            }
            self.target=expected;
            self.label=reply[@"label"];
            self.activeAgent=reply[@"agent"];
            self.activeSession=reply[@"session"] ?: @"";
            if (![previous isEqual:expected]) self.lastSentMarkdown=nil;
            if (expected.length)
                arRecordRecentReceiver(expected,self.label,self.activeAgent,self.activeSession,reply[@"folder"]);
            [self updateLabel];
            if (self.composeActiveInfo) {
                self.composeValLabel.stringValue=@"";
                [self refreshComposeReceiver];
            } else {
                [self flashDockToast:[NSString stringWithFormat:@"→ %@",self.label]];
            }
            if (self.client.isVisible) {
                [self drawSidebar];
                if (!self.showingSettings && !self.showingHistory) [self drawSessions];
            }
            if (self.queueWindow.isVisible) [self redrawQueueWindow];
            arHaptic(NSHapticFeedbackPatternAlignment);
        });
        CFRunLoopWakeUp(CFRunLoopGetMain());
    });
}

- (void)quickSwitchReceiver:(NSMenuItem *)sender {
    if ([sender.representedObject isKindOfClass:NSDictionary.class])
        [self applyQuickReceiverDict:sender.representedObject];
}

- (void)copyLastMarkdown:(id)sender {
    if (!self.lastSentMarkdown.length)
        return;
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:self.lastSentMarkdown forType:NSPasteboardTypeString];
    [self flashDockToast:L(@"✓ 已复制上一条 MD", @"✓ Copied Last MD")];
}

- (void)refreshPermissionMenu {
    if (self.openClientMenuItem)
        self.openClientMenuItem.title = L(@"打开 AgentReview…", @"Open AgentReview…");
    if (self.recentMenuItem) {
        self.recentMenuItem.hidden = getenv("AR_MANUAL_ONLY")!=NULL;
        self.recentMenuItem.title = L(@"快速切换会话", @"Switch Receiver");
        [self rebuildRecentReceiversMenu:self.recentMenuItem.submenu forCompose:NO];
    }
    if (self.lastMdMenuItem) {
        self.lastMdMenuItem.title = L(@"复制上一条批注 MD", @"Copy Last Batch MD");
        self.lastMdMenuItem.hidden = self.lastSentMarkdown.length == 0;
    }
    if (self.verifyMenuItem) {
        self.verifyMenuItem.title = L(@"验收对比…", @"Visual Verify…");
        NSInteger menuPendingCount = [self.pendingVerifyInfo[@"count"] integerValue];
        if (menuPendingCount <= 0 && [self.pendingVerifyInfo[@"comment_id"] length])
            menuPendingCount = 1;
        self.verifyMenuItem.hidden = (self.pendingVerifyInfo == nil || menuPendingCount <= 0);
    }
    if (self.capMenuItem)
        self.capMenuItem.title = L(@"点选 / 框选批注", @"Annotate Screen");
    if (self.pasteMenuItem)
        self.pasteMenuItem.title = L(@"从剪贴板批注", @"Annotate from Clipboard");
    self.recordMenuItem.title =
        self.recSession ? L(@"停止当前录屏", @"Stop Recording")
                        : L(@"选区录屏", @"Record Region");
    if (self.queue.count > 0) {
        self.queueSendItem.hidden = NO;
        self.queueSendItem.title = [NSString
            stringWithFormat:L(@"发送待发队列 (%lu)", @"Send Queue (%lu)"),
                             (unsigned long)self.queue.count];
        self.queueManageItem.hidden = NO;
        self.queueManageItem.title = [NSString
            stringWithFormat:L(@"管理待发队列 (%lu)…", @"Manage Queue (%lu)…"),
                             (unsigned long)self.queue.count];
    } else {
        self.queueSendItem.hidden = YES;
        self.queueManageItem.hidden = YES;
    }
    BOOL dockOn = self.dockEnabled && !self.dockDismissed;
    self.dockToggleItem.title =
        dockOn ? L(@"隐藏悬浮条", @"Hide Dock")
               : L(@"显示悬浮条", @"Show Dock");
    self.dockResetItem.title = L(@"恢复悬浮条自动定位", @"Reset Dock Position");
    self.dockResetItem.hidden = ![NSUserDefaults.standardUserDefaults objectForKey:DockPlacement];
    self.dockMenuQueueItem.hidden = self.queue.count == 0;
    if (self.queue.count > 0) {
        self.dockMenuQueueItem.title = [NSString
            stringWithFormat:L(@"管理待发队列 (%lu 条)…", @"Manage Queue (%lu)…"),
                             (unsigned long)self.queue.count];
    }
    if (self.dockMenuHideAppItem) {
        NSRunningApplication *app = self.lastTargetApp;
        NSString *name = app.localizedName;
        if (name.length && app.bundleIdentifier.length &&
            ![app.bundleIdentifier isEqualToString:@"local.agentreview.desktop"]) {
            self.dockMenuHideAppItem.hidden = NO;
            self.dockMenuHideAppItem.title = [NSString
                stringWithFormat:L(@"不在 %@ 显示悬浮条", @"Hide Dock in %@"), name];
        } else {
            self.dockMenuHideAppItem.hidden = YES;
        }
    }
}

- (void)updateBadgeTitle {
    if (self.sending) {
        self.item.button.title = @" …";
    } else if (self.recSession) {
        NSInteger elapsed = self.recStartDate ? (NSInteger)[[NSDate date] timeIntervalSinceDate:self.recStartDate] : 0;
        self.item.button.title = [NSString stringWithFormat:@" ● %@", formatDurationSec(elapsed)];
    } else if (self.queue.count > 0) {
        self.item.button.title = [NSString stringWithFormat:@" %lu", (unsigned long)self.queue.count];
    } else {
        self.item.button.title = @"";
    }
}

- (BOOL)isStandalone {
    return [[NSBundle.mainBundle objectForInfoDictionaryKey:@"ARStandalone"] boolValue];
}

- (void)recheckPermission:(id)sender {
    if (!self.pendingPermission || self.busy || self.binding || self.recSession) return;
    BOOL screen=[self.pendingPermission isEqual:@"ScreenCapture"];
    BOOL ready=screen ? [self hasScreenPermissionForDock] : AXIsProcessTrusted();
    if (ready) {
        self.pendingPermission=nil;
        [self syncFloatingDock];
        [self showFloatingHudToast:screen ?
            [NSString stringWithFormat:L(@"已授权 · 按 %@ 开始批注",@"Screen access on · Press %@ to annotate"),arCaptureShortcut()]
            : L(@"已开启辅助功能",@"Accessibility is on")];
    } else {
        if (!sender && self.permissionExplained && !self.showingSettings) return;
        self.permissionExplained=YES;
        if (!self.client.visible) [self showClient:nil];
    }
    if (self.client.visible && (!ready || self.showingSettings)) [self general:nil];
}

- (void)applicationDidBecomeActive:(NSNotification *)notification {
    if (self.pendingPermission) {
        [self recheckPermission:nil];
    } else if (self.showingSettings && self.client.visible && !self.busy &&
               (self.lastAXGrant != AXIsProcessTrusted() ||
                self.lastScreenGrant != [self hasScreenPermissionForDock])) {
        [self general:nil];
    }
}

- (BOOL)preparePermission {
    if (self.settingUpSigning) return NO;
    if (self.signingNeedsRestart) {
        alert(L(@"请先重启", @"Restart required"), L(@"签名已更改，重启后再授权。", @"Restart before granting permissions."));
        return NO;
    }
    NSUserDefaults *prefs = NSUserDefaults.standardUserDefaults;
    if ([self isStandalone] || self.signingStable || [prefs boolForKey:@"ARContinueWithTemporarySignature"]) return YES;
    NSAlert *a = arMakeAlert();
    a.messageText = L(@"更新后也想保留授权吗？", @"Keep permissions across updates?");
    a.informativeText = L(@"可在登录钥匙串创建本地签名证书，重新签名并重启后再授权。更换签名可能需要重新授权已有权限。也可直接继续，以后更新时系统可能要求再次授权。",
                          @"Optional signing creates a certificate in your login keychain. Restart before granting access. Changing signatures can invalidate existing grants. If you skip this, updates may require permission again.");
    [a addButtonWithTitle:L(@"设置签名并重启", @"Set Up Signing & Restart")].keyEquivalent = @"";
    [a addButtonWithTitle:L(@"直接继续", @"Continue Without Signing")];
    [a addButtonWithTitle:L(@"取消", @"Cancel")].keyEquivalent = @"\e";
    NSModalResponse result = [a runModal];
    if (result == NSAlertFirstButtonReturn) [self setupSigningNow:nil];
    if (result != NSAlertSecondButtonReturn) return NO;
    [prefs setBool:YES forKey:@"ARContinueWithTemporarySignature"];
    return YES;
}

- (void)openScreenSettings:(id)sender {
    if (![self preparePermission]) return;
    self.permissionExplained=NO;
    if (CGRequestScreenCaptureAccess()) {
        self.pendingPermission=@"ScreenCapture";
        [self recheckPermission:nil];
        return;
    }
    self.pendingPermission=@"ScreenCapture";
    openPrivacyPane(@"Privacy_ScreenCapture");
}

- (void)repairPermission:(NSButton *)sender {
    BOOL ax = sender.tag == 1;
    if (![self preparePermission]) return;
    if (ax ? AXIsProcessTrusted() : CGPreflightScreenCaptureAccess()) {
        [self general:nil];
        return;
    }
    NSAlert *a = arMakeAlert();
    a.messageText = ax ? L(@"重新授权辅助功能？", @"Reset Accessibility?")
                       : L(@"重新授权屏幕录制？", @"Reset Screen Recording?");
    a.informativeText = L(@"仅当系统开关已打开但仍显示未授权时使用。更新或修改签名可能导致旧授权失效。只清除此项的 AgentReview 记录，随后请在系统设置中重新开启并重启应用。",
                          @"Use only if the system switch is already on. A signature change may invalidate an old grant. This clears only this permission for AgentReview. Enable it again in System Settings and restart.");
    [a addButtonWithTitle:L(@"取消", @"Cancel")].keyEquivalent = @"\e";
    [a addButtonWithTitle:L(@"清除旧记录", @"Reset Permission")];
    if ([a runModal] != NSAlertSecondButtonReturn) return;
    NSTask *task = [NSTask new];
    task.launchPath = @"/usr/bin/tccutil";
    task.arguments = arPermissionResetArguments(ax);
    task.terminationHandler = ^(NSTask *done) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (done.terminationStatus)
                alert(L(@"请手动移除旧记录", @"Remove the old entry"),
                      L(@"在系统设置中用 − 移除 AgentReview，再用 + 重新添加。", @"Remove AgentReview with − and add it again with +."));
            if (ax) [self access:nil];
            else [self openScreenSettings:nil];
        });
    };
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) alert(L(@"无法修复", @"Reset failed"), error.localizedDescription);
}

- (BOOL)prepareForRestart {
    if (self.sending || self.binding || self.recSession || self.recPrepActive || self.continuousAnnotating ||
        self.settingUpSigning || self.installingExtra.length || self.busy || self.queueEditBefore) {
        alert(L(@"暂时无法重启",@"Cannot restart yet"),
              L(@"请先完成当前操作。未发送的批注可以保留。",@"Finish the active operation first. Queued notes can stay."));
        return NO;
    }
    return !self.queue.count || [self saveQueueToDisk];
}

- (void)relaunch:(id)sender {
    if (![self prepareForRestart]) return;
    NSString *bundle=NSBundle.mainBundle.bundlePath;
    if (![bundle hasSuffix:@".app"]) return;
    NSTask *task=[NSTask new];
    task.launchPath=@"/usr/bin/open";
    task.arguments=arRestartArguments(bundle,NSProcessInfo.processInfo.environment,self.pendingPermission);
    // Keep the original process and lock until LaunchServices accepts the
    // replacement. A failed launch must leave a working menu and queue.
    self.busy=YES;
    task.terminationHandler=^(NSTask *finished) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (finished.terminationStatus==0) {
                [NSApp terminate:nil];
            } else {
                self.busy=NO;
                alert(L(@"重启失败",@"Could not restart"),
                      L(@"批注已保留。请从应用程序文件夹重新打开 AgentReview。",
                        @"Your notes are saved. Reopen AgentReview from Applications."));
            }
        });
    };
    NSError *error=nil;
    if (![task launchAndReturnError:&error]) {
        self.busy=NO;
        alert(L(@"重启失败",@"Could not restart"),error.localizedDescription);
    }
}

- (void)updateLabel {
    NSString *lbl = self.label.length ? self.label : L(@"手动复制", @"Manual Copy");
    self.item.button.toolTip = [NSString stringWithFormat:@"AgentReview · %@ · %@", lbl, arCaptureShortcut()];
    self.targetStatusItem.title = [NSString stringWithFormat:L(@"当前接收：%@", @"Receiver: %@"), lbl];
}

#include "Client.inc"

- (void)submitComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
}
- (void)cancelComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
}
- (void)queueComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
}

- (void)copyMarkdownComposer:(id)sender {
    [NSApp stopModalWithCode:ARComposeCopyMarkdown];
}

- (void)removeOwnedRecording:(NSDictionary *)entry {
    NSString *path = entry[@"video_path"];
    if ([entry[@"owned_recording"] boolValue] && [path.stringByDeletingLastPathComponent isEqual:supportDir()] &&
        ([@[@"mov", @"mp4"] containsObject:path.pathExtension]) && [[NSUUID alloc] initWithUUIDString:path.lastPathComponent.stringByDeletingPathExtension])
        [NSFileManager.defaultManager removeItemAtPath:path error:nil];
}
- (void)screensChanged:(NSNotification *)note {
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil];
    if (self.recPrepActive) [self cancelRecordingPrep:nil];
    [self syncFloatingDock];
}

- (void)quit:(id)sender {
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil];
    if (self.recPrepActive) [self cancelRecordingPrep:nil];
    if (self.busy || self.sending || self.binding || self.recSession || self.queue.count) {
        NSAlert *confirm = arMakeAlert();
        confirm.messageText = L(@"确认退出 AgentReview？", @"Quit AgentReview?");
        confirm.informativeText =
            self.queue.count
                ? (arUseEnglish()
                       ? [NSString stringWithFormat:@"You have %@ in the queue. They will stay saved locally.",
                                                    arPlural((NSInteger)self.queue.count, @"unsent note", @"unsent notes")]
                       : [NSString stringWithFormat:@"当前有 %lu 条未发送的批注，退出后保留在本机。",
                                                    (unsigned long)self.queue.count])
                : L(@"当前有操作正在进行，确认强制退出？",
                    @"An operation is currently in progress. Force quit anyway?");
        [confirm addButtonWithTitle:L(@"取消", @"Cancel")];
        [confirm addButtonWithTitle:L(@"强制退出", @"Force Quit")];
        if ([confirm runModal] != NSAlertSecondButtonReturn)
            return;
    }
    if (self.recSession) {
        [self.recTimer invalidate];
        self.recTimer = nil;
        [self.recSession stopRunning];
        self.recSession = nil;
        [self hideRecordBorder];
        if (self.recPath.length)
            [NSFileManager.defaultManager removeItemAtPath:self.recPath error:nil];
    }
    if ([self saveQueueToDisk]) [NSApp terminate:nil];
}

- (void)access:(id)sender {
    if (![self preparePermission]) return;
    self.permissionExplained=NO;
    self.pendingPermission=@"Accessibility";
    AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)
                                      @{(__bridge NSString *)kAXTrustedCheckOptionPrompt : @YES});
    openPrivacyPane(@"Privacy_Accessibility");
}

- (BOOL)ensureScreenPermission {
    if (CGPreflightScreenCaptureAccess())
        return YES;
    [self openScreenSettings:nil];
    return NO;
}

// Activating AppKit for the selection panel also raises background windows.
// Keep settings hidden until the user explicitly opens them again.
- (void)beginCaptureUI {
    self.busy = YES;
    [self stopLiveSessionsTimer];
    [self.client orderOut:nil];
    [self.dockPanel orderOut:nil];
}

- (void)pasteShot:(id)sender {
    if (self.binding || self.busy || self.sending)
        return;
    [self beginCaptureUI];
    [NSApp activateIgnoringOtherApps:YES];
    NSImage *img = [[NSImage alloc] initWithPasteboard:NSPasteboard.generalPasteboard];
    if (img)
        [self compose:img info:[@{@"application":L(@"剪贴板",@"Clipboard"),@"minimal":@YES} mutableCopy]];
    else {
        alert(L(@"剪贴板没有图片",@"No image on the clipboard"),
            L(@"先复制一张图片，或按 ⇧⌃⌘4 框选截图，再试一次。",@"Copy an image or press ⇧⌃⌘4 to select an area, then try again."));
        if ([sender isKindOfClass:NSButton.class]) [self.client makeKeyAndOrderFront:nil];
    }
    self.busy = NO;
    [self syncFloatingDock];
}

- (void)showRecordBorderForQuartzRect:(NSRect)r {
    [self hideRecordBorder];
    if (NSIsEmptyRect(r))
        return;
    CGFloat primaryTop = NSMaxY(NSScreen.screens.firstObject.frame);
    NSRect appKit = NSMakeRect(r.origin.x - 3, primaryTop - NSMaxY(r) - 3, r.size.width + 6,
                               r.size.height + 6);
    NSWindow *w = [[NSWindow alloc] initWithContentRect:appKit
                                              styleMask:NSWindowStyleMaskBorderless
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    w.level = NSFloatingWindowLevel;
    w.collectionBehavior =
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    w.opaque = NO;
    w.backgroundColor = NSColor.clearColor;
    w.ignoresMouseEvents = YES;
    w.hasShadow = NO;
    w.contentView = [[ARRecordBorderView alloc] initWithFrame:NSMakeRect(0, 0, appKit.size.width, appKit.size.height)];
    [w orderFrontRegardless];
    self.recBorderWindow = w;
}

- (void)hideRecordBorder {
    if (self.recBorderWindow) {
        [self.recBorderWindow orderOut:nil];
        self.recBorderWindow = nil;
    }
}

- (void)centerPanelOnActiveScreen:(NSWindow *)panel {
    NSScreen *screen = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSPoint mouse = NSEvent.mouseLocation;
    for (NSScreen *s in NSScreen.screens) {
        if (NSPointInRect(mouse, s.frame)) {
            screen = s;
            break;
        }
    }
    if (!screen) {
        [panel center];
        return;
    }
    NSRect v = screen.visibleFrame, f = panel.frame;
    [panel setFrameOrigin:NSMakePoint(floor(v.origin.x + (v.size.width - f.size.width) * 0.5),
                                      floor(v.origin.y + (v.size.height - f.size.height) * 0.52))];
}

static void flushWindowServer(void) {
    [[NSRunLoop currentRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
}

static CGImageRef captureDisplaySCK(CGDirectDisplayID displayID, CGRect localSourcePts,
                                    CGFloat scale) {
    if (@available(macOS 14.0, *)) {
        __block SCDisplay *targetDisplay = nil;
        __block NSArray *ownWindows = nil;
        dispatch_semaphore_t sem1 = dispatch_semaphore_create(0);
        [SCShareableContent
            getShareableContentExcludingDesktopWindows:NO
                                   onScreenWindowsOnly:YES
                                     completionHandler:^(SCShareableContent *content, NSError *err) {
                                       if (!err) {
                                           ownWindows = [content.windows filteredArrayUsingPredicate:[NSPredicate predicateWithBlock:^BOOL(SCWindow *w, NSDictionary *bindings) {
                                               return w.owningApplication.processID == getpid();
                                           }]];
                                           for (SCDisplay *d in content.displays) {
                                               if (d.displayID == displayID) {
                                                   targetDisplay = d;
                                                   break;
                                               }
                                           }
                                       }
                                       dispatch_semaphore_signal(sem1);
                                     }];
        if (dispatch_semaphore_wait(sem1, dispatch_time(DISPATCH_TIME_NOW,
                                                        (int64_t)(0.8 * NSEC_PER_SEC))) != 0 ||
            !targetDisplay)
            return NULL;
        SCContentFilter *filter = [[SCContentFilter alloc] initWithDisplay:targetDisplay
                                                          excludingWindows:ownWindows ?: @[]];
        SCStreamConfiguration *cfg = [SCStreamConfiguration new];
        CGFloat s = MAX(1.0, scale);
        if (!CGRectIsEmpty(localSourcePts)) {
            cfg.sourceRect = localSourcePts;
            cfg.width = (size_t)MAX(1, llround(localSourcePts.size.width * s));
            cfg.height = (size_t)MAX(1, llround(localSourcePts.size.height * s));
        } else {
            cfg.width = (size_t)MAX(1, llround(targetDisplay.width * s));
            cfg.height = (size_t)MAX(1, llround(targetDisplay.height * s));
        }
        cfg.showsCursor = NO;
        __block CGImageRef captured = NULL;
        dispatch_semaphore_t sem2 = dispatch_semaphore_create(0);
        [SCScreenshotManager
            captureImageWithFilter:filter
                     configuration:cfg
                 completionHandler:^(CGImageRef img, NSError *err) {
                   if (img && !err)
                       captured = CGImageRetain(img);
                   dispatch_semaphore_signal(sem2);
                 }];
        dispatch_semaphore_wait(
            sem2, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.2 * NSEC_PER_SEC)));
        return captured;
    }
    return NULL;
}

// Use the front-to-back list. A partial overlap is enough to make automatic
// recapture unsafe, even when both windows belong to the same browser.
static NSArray *arRectValues(CGRect r) {
    return @[@(r.origin.x),@(r.origin.y),@(r.size.width),@(r.size.height)];
}
static CGRect arRectFromValues(NSArray *values) {
    if (![values isKindOfClass:NSArray.class] || values.count!=4) return CGRectZero;
    for (id n in values)
        if (![n isKindOfClass:NSNumber.class] || !isfinite([n doubleValue])) return CGRectZero;
    return CGRectMake([values[0] doubleValue],[values[1] doubleValue],
                      [values[2] doubleValue],[values[3] doubleValue]);
}
static NSDictionary *arVisibleWindow(NSArray *windows, pid_t pid, CGRect region) {
    if (pid<=0 || CGRectIsEmpty(region)) return nil;
    for (NSDictionary *window in windows) {
        NSNumber *alpha=window[(id)kCGWindowAlpha];
        if ((alpha && alpha.doubleValue<=0) || [window[(id)kCGWindowLayer] integerValue]<0) continue;
        CGRect bounds=CGRectZero;
        NSDictionary *geometry=window[(id)kCGWindowBounds];
        if (!geometry || !CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)geometry,&bounds) ||
            !CGRectIntersectsRect(region,bounds)) continue;
        NSNumber *wid=window[(id)kCGWindowNumber];
        if ([window[(id)kCGWindowOwnerPID] intValue]!=pid || !wid.unsignedIntValue ||
            !CGRectContainsRect(CGRectInset(bounds,-0.5,-0.5),region)) return nil;
        return @{@"window_id":wid,@"window_rect":arRectValues(bounds)};
    }
    return nil;
}
static NSArray *arVisibleWindows(void) {
    return CFBridgingRelease(CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly |
        kCGWindowListExcludeDesktopElements,kCGNullWindowID));
}
static BOOL arSameWindow(NSDictionary *anchor, NSDictionary *now, CGFloat scale) {
    if (!now || !anchor[@"window_id"] || ![anchor[@"window_id"] isEqual:now[@"window_id"]]) return NO;
    if ([anchor[@"scale"] doubleValue]>0 && fabs([anchor[@"scale"] doubleValue]-scale)>0.01) return NO;
    return CGRectEqualToRect(arRectFromValues(anchor[@"window_rect"]),arRectFromValues(now[@"window_rect"]));
}
static CGFloat arScaleOfRegion(CGRect region) {
    for (NSScreen *screen in NSScreen.screens) {
        CGDirectDisplayID did=[screen.deviceDescription[@"NSScreenNumber"] unsignedIntValue];
        if (did && CGRectContainsRect(CGDisplayBounds(did),region)) return screen.backingScaleFactor;
    }
    return 0;
}

static CGImageRef captureGlobalQuartzRectSCK(CGRect qRect) {
    if (CGRectIsEmpty(qRect))
        return NULL;
    CGPoint center = CGPointMake(CGRectGetMidX(qRect), CGRectGetMidY(qRect));
    CGDirectDisplayID did = CGMainDisplayID();
    uint32_t count = 0;
    if (CGGetDisplaysWithPoint(center, 1, &did, &count) != kCGErrorSuccess || count == 0)
        did = CGMainDisplayID();
    CGRect db = CGDisplayBounds(did);
    CGRect local = CGRectOffset(qRect, -db.origin.x, -db.origin.y);
    local = CGRectIntersection(local, CGRectMake(0, 0, db.size.width, db.size.height));
    if (CGRectIsEmpty(local))
        return NULL;
    CGFloat scale = 2.0;
    for (NSScreen *sc in NSScreen.screens) {
        if ([sc.deviceDescription[@"NSScreenNumber"] unsignedIntValue] == did) {
            scale = sc.backingScaleFactor;
            break;
        }
    }
    return captureDisplaySCK(did, local, scale);
}

- (NSImage *)captureFrozenDisplay:(NSScreen *)screen {
    if (!screen || !CGPreflightScreenCaptureAccess())
        return nil;
    // Hardware GPU Metal capture via ScreenCaptureKit (~12-20 ms, 0 subprocess, 0 disk I/O!)
    NSNumber *dispNum = screen.deviceDescription[@"NSScreenNumber"];
    if (dispNum) {
        CGImageRef cg = captureDisplaySCK((CGDirectDisplayID)dispNum.unsignedIntValue, CGRectZero,
                                          screen.backingScaleFactor);
        if (cg) {
            NSImage *img = [[NSImage alloc] initWithCGImage:cg
                                                       size:NSMakeSize(CGImageGetWidth(cg),
                                                                       CGImageGetHeight(cg))];
            CGImageRelease(cg);
            if (img)
                return img;
        }
    }
    NSUInteger idx = [NSScreen.screens indexOfObject:screen];
    if (idx == NSNotFound)
        return nil;
    NSString *path = [NSTemporaryDirectory()
        stringByAppendingPathComponent:[NSUUID.UUID.UUIDString stringByAppendingString:@"-freeze.bmp"]];
    NSTask *task = [NSTask new];
    task.launchPath = @"/usr/sbin/screencapture";
    task.arguments = @[ @"-x", @"-t", @"bmp", @"-D", [NSString stringWithFormat:@"%lu", (unsigned long)(idx + 1)], path ];
    if ([task launchAndReturnError:nil])
        [task waitUntilExit];
    NSData *bytes = [NSData dataWithContentsOfFile:path];
    [NSFileManager.defaultManager removeItemAtPath:path error:nil];
    return bytes ? [[NSImage alloc] initWithData:bytes] : nil;
}

- (NSString *)draftFile {
    return [supportDir() stringByAppendingPathComponent:@"draft.json"];
}
- (void)toggleDrafts:(NSMenuItem *)sender {
    BOOL enabled = sender.state != NSControlStateValueOn;
    if (enabled) {
        NSAlert *a = arMakeAlert();
        a.messageText = L(@"自动保存一份本地草稿？",@"Keep one local draft?");
        a.informativeText = L(@"保存已渲染截图和文字。检测可能遗漏敏感内容。主动取消或关闭此功能时清除。", @"Keeps the rendered image and note. Scans may miss secrets. Cancel or disable to erase.");
        [a addButtonWithTitle:L(@"开启",@"Enable")]; [a addButtonWithTitle:L(@"取消",@"Cancel")];
        if ([a runModal] != NSAlertFirstButtonReturn) return;
    }
    [NSUserDefaults.standardUserDefaults setBool:enabled forKey:@"saveDrafts"];
    sender.state = enabled ? NSControlStateValueOn : NSControlStateValueOff;
    if (!enabled) {
        [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(writeDraft) object:nil];
        if (arPrivateDirectory(supportDir()) && [NSFileManager.defaultManager fileExistsAtPath:self.draftFile] &&
            ![NSFileManager.defaultManager removeItemAtPath:self.draftFile error:nil])
            alert(L(@"草稿未清除",@"Draft was not cleared"),L(@"请检查磁盘权限。",@"Check disk permissions."));
    }
}
- (void)scheduleDraft {
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(writeDraft) object:nil];
    if (![NSUserDefaults.standardUserDefaults boolForKey:@"saveDrafts"] || !self.activeCanvas || self.composeActiveInfo[@"practice"]) return;
    if (!self.activeField.stringValue.length || self.pendingSecretRects.count) {
        [self clearDraftFor:self.composeActiveInfo];
        return;
    }
    [self performSelector:@selector(writeDraft) withObject:nil afterDelay:0.65 inModes:@[NSModalPanelRunLoopMode]];
}
- (void)writeDraft {
    if (![NSUserDefaults.standardUserDefaults boolForKey:@"saveDrafts"] || self.composeActiveInfo[@"practice"] ||
        !self.activeCanvas || self.scanningSecrets || self.pendingSecretRects.count || !self.secretBanner.hidden ||
        !self.activeField.stringValue.length || [(NSTextView *)self.activeField.currentEditor hasMarkedText] ||
        !arPrivateDirectory(supportDir())) return;
    NSImage *rendered = [self.activeCanvas renderedImage];
    NSData *png = rendered ? pngFor(rendered) : nil;
    if (!png.length) return;
    if (!self.composeActiveInfo[@"draft_id"]) self.composeActiveInfo[@"draft_id"] = NSUUID.UUID.UUIDString;
    NSDictionary *draft = @{@"draft_id":self.composeActiveInfo[@"draft_id"],@"text":arRedactedText(self.activeField.stringValue),@"png":[png base64EncodedStringWithOptions:0]};
    NSData *data = [NSJSONSerialization dataWithJSONObject:draft options:0 error:nil];
    if (![data writeToFile:self.draftFile atomically:YES]) self.composeValLabel.stringValue = L(@"草稿保存失败",@"Draft save failed");
    else chmod(self.draftFile.fileSystemRepresentation,0600);
}
- (void)clearDraftFor:(NSDictionary *)entry {
    if (!entry[@"draft_id"]) return;
    NSData *data = arPrivateDirectory(supportDir()) && arPrivateFile(self.draftFile,192*1024*1024) ? [NSData dataWithContentsOfFile:self.draftFile] : nil;
    NSDictionary *draft = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    if ([draft isKindOfClass:NSDictionary.class] && [draft[@"draft_id"] isEqual:entry[@"draft_id"]])
        [NSFileManager.defaultManager removeItemAtPath:self.draftFile error:nil];
}
- (void)restoreDraft:(id)sender {
    if (self.busy || self.sending || self.recSession) return;
    NSData *data = arPrivateDirectory(supportDir()) && arPrivateFile(self.draftFile,192*1024*1024) ? [NSData dataWithContentsOfFile:self.draftFile] : nil;
    NSDictionary *draft = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    NSData *bytes = [draft isKindOfClass:NSDictionary.class] && [draft[@"png"] isKindOfClass:NSString.class]
        ? [[NSData alloc] initWithBase64EncodedString:draft[@"png"] options:0] : nil;
    NSImage *img = bytes ? [[NSImage alloc] initWithData:bytes] : nil;
    if (!img || ![draft[@"text"] isKindOfClass:NSString.class] || ![draft[@"draft_id"] isKindOfClass:NSString.class]) {
        [self flashDockToast:L(@"暂无草稿",@"No saved draft")]; return;
    }
    self.busy = YES;
    [self compose:img info:[@{@"minimal":@YES, @"draft_id":draft[@"draft_id"] ?: @"", @"text":draft[@"text"], @"application":L(@"恢复草稿 · 请核对接收者",@"Restored · Check receiver")} mutableCopy]];
    self.busy = NO;
}
- (void)timedCapture:(id)sender {
    [self showFloatingHudToast:L(@"3 秒后截图", @"Capturing in 3 seconds")];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{ [self capture:nil]; });
}
- (void)toggleCaptureBlock:(id)sender {
    NSRunningApplication *app = self.lastTargetApp ?: NSWorkspace.sharedWorkspace.frontmostApplication;
    NSString *bid = app.bundleIdentifier;
    if (!bid.length) return;
    NSMutableArray *ids = [[NSUserDefaults.standardUserDefaults stringArrayForKey:@"blockedCapture"] mutableCopy] ?: [NSMutableArray array];
    BOOL blocked = [ids containsObject:bid];
    NSAlert *a = arMakeAlert();
    a.messageText = [NSString stringWithFormat:@"%@ %@", blocked ? L(@"恢复采集", @"Allow capture of") : L(@"禁止采集", @"Block capture of"), app.localizedName ?: bid];
    a.informativeText = L(@"仅限制以前台应用为目标的截图和录屏，其他窗口中的可见内容仍可能出现。", @"Applies to the active app only. Visible background windows may still appear.");
    [a addButtonWithTitle:L(@"确认", @"Confirm")]; [a addButtonWithTitle:L(@"取消", @"Cancel")];
    if ([a runModal] != NSAlertFirstButtonReturn) return;
    if (blocked) [ids removeObject:bid]; else [ids addObject:bid];
    [NSUserDefaults.standardUserDefaults setObject:ids forKey:@"blockedCapture"];
}
- (BOOL)blockedCapture:(NSString *)bid {
    return bid.length && [[NSUserDefaults.standardUserDefaults stringArrayForKey:@"blockedCapture"] containsObject:bid];
}
- (void)practiceCapture:(id)sender {
    if (self.busy || self.binding || self.sending || self.recSession ||
        self.continuousAnnotating || self.recPrepActive || NSApp.modalWindow) return;
    self.busy=YES;
    [NSApp activateIgnoringOtherApps:YES];
    ComposePanel *panel=arPracticeWindow(298,L(@"1 / 3   选中要改的地方",@"1 / 3   Select an area"),
        L(@"点一下蓝色按钮，或在示例图上拖出一个框。",@"Click the blue button, or drag a box anywhere in the sample."));
    ARPracticeSelection *area=[[ARPracticeSelection alloc] initWithFrame:NSMakeRect(24,82,544,126)];
    area.identifier=@"practiceSelection";
    area.sample=arPracticeSample();
    [panel.contentView addSubview:area];
    ARActionButton *cancel = actionBtn(panel.contentView, L(@"取消", @"Cancel"),
                                       NSMakeRect(24, 25, 80, 32), self,
                                       @selector(cancelComposer:), ARBtnSecondary, nil);
    cancel.cornerRadius = 8.5;
    cancel.keyEquivalent = @"\e";
    ARActionButton *select = actionBtn(panel.contentView, L(@"选中按钮", @"Select Button"),
                                       NSMakeRect(414, 25, 154, 32), self,
                                       @selector(submitComposer:), ARBtnPrimary, @"viewfinder");
    select.keyEquivalent=@"\r";
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    NSModalResponse result=[NSApp runModalForWindow:panel];
    [panel orderOut:nil];
    if (result==NSAlertFirstButtonReturn) {
        NSRect rect=NSIsEmptyRect(area.selection) ? NSInsetRect(arPracticeButton(),-14,-14) : area.selection;
        NSRect norm=NSMakeRect(rect.origin.x/area.bounds.size.width,rect.origin.y/area.bounds.size.height,
                              rect.size.width/area.bounds.size.width,rect.size.height/area.bounds.size.height);
        NSImage *crop=cropImageProportional(area.sample,norm);
        if (crop) [self compose:crop info:[@{@"practice":@YES, @"minimal":@YES} mutableCopy]];
    }
    self.busy=NO;
}

- (BOOL)showPracticePreview:(NSImage *)image note:(NSString *)note {
    ComposePanel *panel=arPracticeWindow(402,L(@"3 / 3   查看批注",@"3 / 3   Review your annotation"),
        L(@"这是你选中的图片和修改意见。练习不会发送，也不写入历史。",
          @"Only this image and note are included. Nothing is sent or saved to history."));
    NSView *root=panel.contentView;
    root.identifier=@"practiceResult";
    ARDynamicBox *card=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(24,118,544,199)];
    card.bgColor=arCardBg();
    card.cornerRadius=12;
    card.borderColor=arCardBorder();
    card.borderWidth=1;
    [root addSubview:card];
    NSImageView *view=[[NSImageView alloc] initWithFrame:NSMakeRect(14,78,516,108)];
    view.image=image;
    view.imageScaling=NSImageScaleProportionallyUpOrDown;
    [card addSubview:view];
    hairline(card,16,70,512);
    NSScrollView *scroll=[[NSScrollView alloc] initWithFrame:NSMakeRect(16,11,512,48)];
    scroll.drawsBackground=NO;
    scroll.hasVerticalScroller=YES;
    scroll.autohidesScrollers=YES;
    NSTextView *body=[[NSTextView alloc] initWithFrame:scroll.contentView.bounds];
    body.editable=NO;
    body.drawsBackground=NO;
    body.font=[NSFont systemFontOfSize:14 weight:NSFontWeightMedium];
    body.textColor=NSColor.labelColor;
    body.string=note;
    scroll.documentView=body;
    [card addSubview:scroll];
    NSString *hint=[NSString stringWithFormat:L(@"下次按 %@ 批注自己的屏幕。也可以直接从剪贴板开始。",
                        @"Use %@ to annotate your screen, or start with the clipboard."),arCaptureShortcut()];
    caption(root,hint,NSMakeRect(24,82,544,20),12.5,NO);
    ARActionButton *backPractice = actionBtn(root,L(@"返回修改",@"Edit Note"),NSMakeRect(24,24,116,32),self,
              @selector(cancelComposer:),ARBtnSecondary,@"chevron.left");
    backPractice.cornerRadius = 8.5;
    actionBtn(root,L(@"复制意见",@"Copy Note"),NSMakeRect(288,24,138,32),self,
              @selector(copyMarkdownComposer:),ARBtnSecondary,@"doc.on.doc");
    actionBtn(root,L(@"完成练习",@"Finish"),NSMakeRect(436,24,132,32),self,
              @selector(submitComposer:),ARBtnPrimary,@"checkmark").keyEquivalent=@"\r";
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    NSModalResponse result=[NSApp runModalForWindow:panel];
    [panel orderOut:nil];
    if (result==ARComposeCopyMarkdown) {
        if (![self reviewNoteForSecrets]) return NO;
        [NSPasteboard.generalPasteboard clearContents];
        [NSPasteboard.generalPasteboard setString:note forType:NSPasteboardTypeString];
    }
    return result==NSAlertFirstButtonReturn || result==ARComposeCopyMarkdown;
}

static BOOL arLiveChrome(NSRect window, NSPoint point);
AR_LIVE_CAPTURE_METHODS

- (void)capture:(id)sender {
    if (self.binding || self.busy || self.sending || self.recSession)
        return;
    [self startContinuousAnnotation:sender];
}
- (void)captureFrozenNow:(id)sender {
    if (self.binding || self.busy || self.sending || self.recSession)
        return;
    [self beginCaptureUI];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    if (targetApp.terminated)
        targetApp = nil;
    if ([self blockedCapture:targetApp.bundleIdentifier]) {
        self.busy = NO;
        [self syncFloatingDock];
        [self flashDockToast:L(@"此应用已禁止采集", @"Capture blocked for this app")];
        return;
    }
    NSMutableDictionary *info = contextForApp(targetApp);
    NSArray *visibleWindows = CGPreflightScreenCaptureAccess() ? arVisibleWindows() : nil;

    // Snapshot ALL connected displays BEFORE activating our app so secondary monitors also have
    // frozen dropdowns/tooltips, loupe, C hex picker, and Vision slide detection.
    NSScreen *mouseScreen = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSMutableDictionary<NSNumber *, NSImage *> *frozenMap = [NSMutableDictionary dictionary];
    for (NSScreen *s in NSScreen.screens) {
        if (NSPointInRect(NSEvent.mouseLocation, s.frame))
            mouseScreen = s;
        NSNumber *dnum = s.deviceDescription[@"NSScreenNumber"];
        NSImage *fimg = [self captureFrozenDisplay:s];
        if (dnum && fimg)
            frozenMap[dnum] = fimg;
    }
    if (frozenMap.count)
        info[@"_frozen_map"] = frozenMap;
    NSNumber *mNum = mouseScreen.deviceDescription[@"NSScreenNumber"];
    if (mNum && frozenMap[mNum]) {
        info[@"_frozen_img"] = frozenMap[mNum];
        info[@"_frozen_screen"] = mouseScreen;
    }

    [NSApp activateIgnoringOtherApps:YES];
    if ([self ensureScreenPermission]) {
        NSRect r = [self selectRegionForApp:targetApp info:info allowHover:YES];
        NSImage *cropped = info[@"_cropped_img"];
        NSNumber *dragScale = info[@"_drag_scale"];
        [info removeObjectForKey:@"_frozen_map"];
        [info removeObjectForKey:@"_frozen_img"];
        [info removeObjectForKey:@"_frozen_screen"];
        [info removeObjectForKey:@"_cropped_img"];
        [info removeObjectForKey:@"_drag_scale"];
        if (r.size.width >= 4 && r.size.height >= 4) {
            info[@"screen_rect"] =
                @[ @(r.origin.x), @(r.origin.y), @(r.size.width), @(r.size.height) ];
            NSDictionary *window = arVisibleWindow(visibleWindows,targetApp.processIdentifier,NSRectToCGRect(r));
            if (window) [info addEntriesFromDictionary:window];
            info[@"size_pt"] = @[ @(round(r.size.width)), @(round(r.size.height)) ];
            info[@"scale"] = dragScale ?: @(mouseScreen ? mouseScreen.backingScaleFactor : 2.0);
            info[@"appearance"] = arIsDarkAppearance(nil) ? @"dark" : @"light";
            NSImage *img = cropped;
            if (!img) {
                flushWindowServer();
                NSString *path = [NSTemporaryDirectory()
                    stringByAppendingPathComponent:[NSUUID.UUID.UUIDString
                                                       stringByAppendingString:@".png"]];
                NSTask *task = [NSTask new];
                task.launchPath = @"/usr/sbin/screencapture";
                task.arguments =
                    @[ @"-x", @"-R", [info[@"screen_rect"] componentsJoinedByString:@","], path ];
                if ([task launchAndReturnError:nil])
                    [task waitUntilExit];
                NSData *bytes = [NSData dataWithContentsOfFile:path];
                [NSFileManager.defaultManager removeItemAtPath:path error:nil];
                img = bytes ? [[NSImage alloc] initWithData:bytes] : nil;
            }
            if (img) {
                [self compose:img info:info];
            } else {
                alert(L(@"截图失败", @"Capture Failed"),
                      L(@"请检查屏幕录制权限，或改用剪贴板批注。",
                        @"Check Screen Recording permission or start from the clipboard."));
            }
        }
    } else {
        [info removeObjectForKey:@"_frozen_map"];
        [info removeObjectForKey:@"_frozen_img"];
        [info removeObjectForKey:@"_frozen_screen"];
    }
    self.busy = NO;
    [self updateBadgeTitle];
    [self syncFloatingDock];
}

- (void)toggleRecord:(id)sender {
    if (self.recSession) {
        [self stopRecording];
        return;
    }
    [self startRecordingPrep:sender];
}
- (void)toggleRecordDirect:(id)sender {
    if (self.recSession) {
        [self stopRecording];
        return;
    }
    if (self.binding || self.busy || self.sending)
        return;
    [self beginCaptureUI];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    if (targetApp.terminated)
        targetApp = nil;
    if ([self blockedCapture:targetApp.bundleIdentifier]) {
        self.busy = NO;
        [self syncFloatingDock];
        [self flashDockToast:L(@"此应用已禁止采集", @"Capture blocked for this app")];
        return;
    }
    NSMutableDictionary *info = contextForApp(targetApp);
    [NSApp activateIgnoringOtherApps:YES];
    if ([self ensureScreenPermission]) {
        NSRect r = [self selectRegionForApp:targetApp info:info allowHover:NO];
        if (!NSIsEmptyRect(r) && (r.size.width < 20 || r.size.height < 20)) {
            [info removeObjectForKey:@"_display_id"];
            [info removeObjectForKey:@"_crop_rect"];
            alert(L(@"录屏区域太小", @"Selection Too Small"),
                  L(@"请拖拽至少 20 × 20 像素的区域再开始录屏。",
                    @"Drag a region at least 20 × 20 pixels to start recording."));
        } else if (r.size.width >= 20 && r.size.height >= 20) {
            info[@"screen_rect"] =
                @[ @(r.origin.x), @(r.origin.y), @(r.size.width), @(r.size.height) ];
            CGDirectDisplayID displayID =
                info[@"_display_id"] ? (CGDirectDisplayID)[info[@"_display_id"] unsignedIntValue]
                                     : CGMainDisplayID();
            NSRect cropRect =
                info[@"_crop_rect"] ? [info[@"_crop_rect"] rectValue] : NSZeroRect;
            [info removeObjectForKey:@"_display_id"];
            [info removeObjectForKey:@"_crop_rect"];

            NSString *path = [supportDir()
                stringByAppendingPathComponent:[NSUUID.UUID.UUIDString
                                                   stringByAppendingString:@".mov"]];
            AVCaptureSession *session = [AVCaptureSession new];
            AVCaptureScreenInput *input =
                [[AVCaptureScreenInput alloc] initWithDisplayID:displayID];
            if (!NSIsEmptyRect(cropRect))
                input.cropRect = NSRectToCGRect(cropRect);
            input.capturesCursor = YES;
            input.capturesMouseClicks = YES;
            input.minFrameDuration = CMTimeMake(1, 20);
            AVCaptureMovieFileOutput *output = [AVCaptureMovieFileOutput new];
            output.maxRecordedDuration = CMTimeMakeWithSeconds(60, 1);

            if (input && [session canAddInput:input] && [session canAddOutput:output]) {
                [session addInput:input];
                [session addOutput:output];
                [session startRunning];
                self.recSession = session;
                self.recOutput = output;
                self.recPath = path;
                self.recInfo = info;
                self.recStartDate = [NSDate date];
                [self showRecordBorderForQuartzRect:r];
                [output startRecordingToOutputFileURL:[NSURL fileURLWithPath:path]
                                    recordingDelegate:self];
                self.recTimer = [NSTimer scheduledTimerWithTimeInterval:0.5
                                                                 target:self
                                                               selector:@selector(tickRecording)
                                                               userInfo:nil
                                                                repeats:YES];
                [self updateBadgeTitle];
                if (targetApp)
                    [targetApp activateWithOptions:0];
            } else {
                alert(L(@"无法开始录屏", @"Cannot Start Recording"),
                      L(@"请检查屏幕录制权限后重试。", @"Check Screen Recording permission and try again."));
            }
        }
    }
    self.busy = NO;
    [self syncFloatingDock];
}

- (void)tickRecording {
    [self updateBadgeTitle];
    [self layoutFloatingDock];
}

- (void)stopRecording {
    if (!self.recSession)
        return;
    [self.recTimer invalidate];
    self.recTimer = nil;
    [self hideRecordBorder];
    if (self.recOutput.isRecording) {
        [self.recOutput stopRecording];
    } else {
        [self.recSession stopRunning];
        self.recSession = nil;
        self.recOutput = nil;
        self.recPath = nil;
        self.recInfo = nil;
        self.recStartDate = nil;
        [self updateBadgeTitle];
        [self syncFloatingDock];
    }
}

- (void)captureOutput:(AVCaptureFileOutput *)output
    didFinishRecordingToOutputFileAtURL:(NSURL *)outputFileURL
                        fromConnections:(NSArray<AVCaptureConnection *> *)connections
                                  error:(NSError *)error {
    dispatch_async(dispatch_get_main_queue(), ^{
      [self finishRecordingAtPath:outputFileURL.path error:error];
    });
}

- (NSImage *)thumbnailForVideoAtPath:(NSString *)path {
    AVURLAsset *asset = [AVURLAsset URLAssetWithURL:[NSURL fileURLWithPath:path] options:nil];
    AVAssetImageGenerator *gen = [AVAssetImageGenerator assetImageGeneratorWithAsset:asset];
    gen.appliesPreferredTrackTransform = YES;
    gen.maximumSize = CGSizeMake(720, 480);
    CGImageRef cg = [gen copyCGImageAtTime:CMTimeMakeWithSeconds(0.15, 600)
                                actualTime:NULL
                                     error:nil];
    if (!cg)
        return nil;
    NSImage *im = [[NSImage alloc] initWithCGImage:cg size:NSZeroSize];
    CGImageRelease(cg);
    return im;
}

- (void)finishRecordingAtPath:(NSString *)path error:(NSError *)error {
    [self.recTimer invalidate];
    self.recTimer = nil;
    [self hideRecordBorder];
    [self.recSession stopRunning];
    NSMutableDictionary *info = self.recInfo ?: [NSMutableDictionary dictionary];
    NSInteger durMs =
        self.recStartDate
            ? (NSInteger)([[NSDate date] timeIntervalSinceDate:self.recStartDate] * 1000.0)
            : 0;
    self.recSession = nil;
    self.recOutput = nil;
    self.recPath = nil;
    self.recInfo = nil;
    self.recStartDate = nil;
    [self updateBadgeTitle];

    NSFileManager *fm = NSFileManager.defaultManager;
    NSDictionary *attrs = path ? [fm attributesOfItemAtPath:path error:nil] : nil;
    BOOL hasVideo = attrs && [attrs fileSize] >= 1024;
    if (!hasVideo) {
        if (path)
            [fm removeItemAtPath:path error:nil];
        alert(L(@"录屏未能保存", @"Recording Not Saved"),
              error.localizedDescription
                  ?: L(@"录制时间过短或未捕获到画面，请检查屏幕录制权限后重试。",
                       @"Clip was too short or no frames were captured. Check Screen Recording permission and try again."));
        [self syncFloatingDock];
        return;
    }

    [self beginCaptureUI];
    [NSApp activateIgnoringOtherApps:YES];

    info[@"video_path"] = path;
    info[@"owned_recording"] = @YES;
    info[@"duration_ms"] = @(MAX(500, durMs));
    NSImage *thumb = [self thumbnailForVideoAtPath:path];
    [self composeRecording:thumb durationMs:MAX(500, durMs) info:info];
    self.busy = NO;
    [self updateBadgeTitle];
    [self syncFloatingDock];
}

- (NSString *)composeSendTitleForLinked:(BOOL)linked {
    NSUInteger queued = [self matchingQueue:NO].count;
    if (linked)
        return queued > 0 ? [NSString stringWithFormat:L(@"发送全部 (%lu)", @"Send All (%lu)"),
                                                       (unsigned long)(queued + 1)]
                          : L(@"立即发送", @"Send Now");
    return queued > 0 ? [NSString stringWithFormat:L(@"复制全部 (%lu)", @"Copy All (%lu)"),
                                                   (unsigned long)(queued + 1)]
                      : L(@"复制 Markdown", @"Copy Markdown");
}

- (void)showFloatingHudToast:(NSString *)text {
    if (!text.length)
        return;
    NSFont *f = [NSFont systemFontOfSize:12.5 weight:NSFontWeightSemibold];
    CGFloat w = MAX(124, MIN(300, ceil([text sizeWithAttributes:@{NSFontAttributeName : f}].width) + 32));
    CGFloat h = 36;
    NSScreen *scr = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSRect vis = scr ? scr.visibleFrame : NSMakeRect(0, 0, 1280, 800);
    NSRect frame = NSMakeRect(NSMaxX(vis) - w - 20, vis.origin.y + 22, w, h);
    if (!self.toastPanel) {
        NSPanel *p = [[DockPanel alloc] initWithContentRect:frame
                                                  styleMask:NSWindowStyleMaskBorderless |
                                                            NSWindowStyleMaskNonactivatingPanel
                                                    backing:NSBackingStoreBuffered
                                                      defer:NO];
        p.level = NSFloatingWindowLevel;
        p.collectionBehavior =
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
        p.opaque = NO;
        p.backgroundColor = NSColor.clearColor;
        p.hasShadow = YES;
        p.ignoresMouseEvents = YES;
        self.toastPanel = p;
    }
    [self.toastPanel setFrame:frame display:NO];
    ARDockCapsuleView *pill = [[ARDockCapsuleView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    pill.wantsLayer = YES;
    NSTextField *lbl = [NSTextField labelWithString:text];
    lbl.frame = NSMakeRect(12, 9, w - 24, 18);
    lbl.alignment = NSTextAlignmentCenter;
    lbl.font = f;
    lbl.textColor = NSColor.whiteColor;
    [pill addSubview:lbl];
    self.toastPanel.contentView = pill;
    self.toastPanel.alphaValue = 0.0;
    [self.toastPanel orderFrontRegardless];
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *ctx) {
      ctx.duration = 0.14;
      ctx.timingFunction = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut];
      self.toastPanel.animator.alphaValue = 1.0;
    } completionHandler:nil];
    NSUInteger hudSeq = ++self.toastSeq;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2.0 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      if (self.toastSeq == hudSeq && !self.dockToast.length) {
          [NSAnimationContext runAnimationGroup:^(NSAnimationContext *ctx) {
            ctx.duration = 0.22;
            ctx.timingFunction = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseIn];
            self.toastPanel.animator.alphaValue = 0.0;
          } completionHandler:^{
            if (self.toastSeq == hudSeq && !self.dockToast.length)
                [self.toastPanel orderOut:nil];
          }];
      }
    });
}

- (void)statusItemClicked:(id)sender {
    NSEvent *ev = NSApp.currentEvent;
    BOOL rightClick = (ev.type == NSEventTypeRightMouseUp) ||
                      ((ev.modifierFlags & NSEventModifierFlagControl) != 0);
    if (rightClick) {
        self.item.menu = self.statusMenu;
        [self.item.button performClick:nil];
    } else if (self.client.isVisible && self.client.isKeyWindow && NSApp.isActive) {
        [self.client orderOut:nil];
    } else {
        [self showClient:nil];
    }
}

- (void)menuDidClose:(NSMenu *)menu {
    if (menu == self.statusMenu)
        self.item.menu = nil;
}

- (void)flashDockToast:(NSString *)text {
    arHaptic(NSHapticFeedbackPatternGeneric);
    NSUInteger seq = ++self.toastSeq;
    self.dockToast = text;
    self.item.button.title = @" ✓";
    if (self.dockPanel.isVisible)
        [self layoutFloatingDock];
    else
        [self showFloatingHudToast:text];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2.2 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      if (self.toastSeq != seq)
          return;
      self.dockToast = nil;
      [self.toastPanel orderOut:nil];
      [self updateBadgeTitle];
      [self layoutFloatingDock];
      [self syncFloatingDock];
    });
}

#include "Recording.inc"

static BOOL isCanvasSlideApp(NSString *bundleId) {
    if (!bundleId.length)
        return NO;
    for (NSString *prefix in @[
             @"com.microsoft.Powerpoint", @"com.microsoft.Word", @"com.microsoft.Excel",
             @"com.apple.iWork.Keynote", @"com.apple.iWork.Pages", @"com.apple.iWork.Numbers",
             @"com.kingsoft.wpsoffice", @"com.libreoffice.", @"com.apple.Preview",
             @"com.figma.", @"com.bohemiancoding.sketch", @"com.adobe.Acrobat",
             @"com.adobe.Reader", @"com.readdle.PDFExpert", @"com.adobe.InDesign",
             @"com.seriflabs.affinity", @"org.inkscape.Inkscape", @"com.apple.freeform"
         ]) {
        if ([bundleId hasPrefix:prefix])
            return YES;
    }
    return NO;
}

static NSArray<NSDictionary *> *arBuildVisualElements(CGImageRef cg, NSRect screenFrame,
                                                      CGFloat primaryTop, NSRect winQuartz,
                                                      BOOL includeRects) {
    if (!cg)
        return @[];
    CGRect screenQ = CGRectMake(screenFrame.origin.x, primaryTop - NSMaxY(screenFrame),
                                screenFrame.size.width, screenFrame.size.height);
    CGRect roiQ = (!NSIsEmptyRect(winQuartz) && winQuartz.size.width > 80 && winQuartz.size.height > 80)
                      ? CGRectIntersection(NSRectToCGRect(winQuartz), screenQ)
                      : screenQ;
    if (CGRectIsEmpty(roiQ) || roiQ.size.width < 60 || roiQ.size.height < 60)
        roiQ = screenQ;

    size_t pw = CGImageGetWidth(cg), ph = CGImageGetHeight(cg);
    if (pw < 32 || ph < 32)
        return @[];
    CGFloat sx = (CGFloat)pw / MAX(1.0, screenQ.size.width);
    CGFloat sy = (CGFloat)ph / MAX(1.0, screenQ.size.height);
    CGRect cropPx = CGRectIntersection(
        CGRectIntegral(CGRectMake((roiQ.origin.x - screenQ.origin.x) * sx,
                                  (roiQ.origin.y - screenQ.origin.y) * sy,
                                  roiQ.size.width * sx, roiQ.size.height * sy)),
        CGRectMake(0, 0, (CGFloat)pw, (CGFloat)ph));
    if (CGRectIsEmpty(cropPx) || cropPx.size.width < 32 || cropPx.size.height < 32)
        return @[];
    CGImageRef roiCG = CGImageCreateWithImageInRect(cg, cropPx);
    if (!roiCG)
        return @[];

    // Hover needs line geometry only. Reading the entire window in every
    // language is costly and also retains unrelated text in the hover cache.
    VNDetectTextRectanglesRequest *textReq = [VNDetectTextRectanglesRequest new];
    textReq.reportCharacterBoxes = NO;
    VNDetectRectanglesRequest *rectReq = [[VNDetectRectanglesRequest alloc] init];
    rectReq.maximumObservations = 18;
    rectReq.minimumConfidence = 0.90f;
    rectReq.minimumSize = 0.04f;
    rectReq.minimumAspectRatio = 0.12f;

    __block ARTextureGrid texture=(ARTextureGrid){0};
    __block NSArray *fills=nil,*bands=nil;
    dispatch_apply(includeRects ? 2 : 1, DISPATCH_APPLY_AUTO, ^(size_t i) {
        @autoreleasepool {
            if (i==1) {
                NSArray *textBounds=nil;
                fills=arVisualRegions(roiCG,roiQ,&textBounds);
                bands=textBounds;
            } else {
                if (includeRects) texture=arTextureGrid(roiCG);
                CGImageRef input=arVisionInput(roiCG,&texture);
                VNImageRequestHandler *handler=[[VNImageRequestHandler alloc] initWithCGImage:input options:@{}];
                [handler performRequests:includeRects ? @[textReq,rectReq] : @[textReq] error:nil];
                CGImageRelease(input);
            }
        }
    });
    CGImageRelease(roiCG);
    NSMutableArray<NSDictionary *> *out = [NSMutableArray array];
    NSMutableArray<NSDictionary *> *textLines = [NSMutableArray array];
    CGFloat roiArea = roiQ.size.width * roiQ.size.height;

    for (VNTextObservation *obs in textReq.results) {
        CGRect bb = obs.boundingBox;
        CGFloat qx = roiQ.origin.x + bb.origin.x * roiQ.size.width - 4.0;
        CGFloat qy = roiQ.origin.y + (1.0 - CGRectGetMaxY(bb)) * roiQ.size.height - 3.0;
        CGFloat qw = bb.size.width * roiQ.size.width + 8.0;
        CGFloat qh = bb.size.height * roiQ.size.height + 6.0;
        if (qw < 12 || qh < 10)
            continue;
        NSRect qr = NSMakeRect(qx, qy, qw, qh);
        arAddFill(textLines,qr,@"SlideText",L(@"文本行",@"Text line"));
    }
    NSArray *lines=arTrimMarkers(arReconcileText(textLines,bands),fills);
    [out addObjectsFromArray:lines];
    [out addObjectsFromArray:arGroupTextLines(lines,roiArea)];
    for (NSDictionary *fill in fills) {
        NSRect rect=[fill[@"rect"] rectValue];
        if (NSHeight(rect)<64 && ![fill[@"meta"][@"role"] isEqual:@"VisualMarker"] && arInsideText(rect,lines)) continue;
        [out addObject:fill];
    }

    // Add detected cards, charts, tables, images & slide shapes (slide/canvas apps only)
    for (VNRectangleObservation *rob in (includeRects ? rectReq.results : @[])) {
        CGRect bb = rob.boundingBox;
        if (arTextureInterior(&texture,bb)) continue;
        CGFloat qx = roiQ.origin.x + bb.origin.x * roiQ.size.width;
        CGFloat qy = roiQ.origin.y + (1.0 - CGRectGetMaxY(bb)) * roiQ.size.height;
        CGFloat qw = bb.size.width * roiQ.size.width;
        CGFloat qh = bb.size.height * roiQ.size.height;
        CGFloat area = qw * qh;
        if (rob.confidence < 0.90f || qw < 28 || qh < 22 || area > roiArea * 0.76)
            continue;
        if (qh<64) {
            BOOL textOutline=NO;
            for (NSDictionary *line in lines) {
                NSRect r=[line[@"rect"] rectValue];
                NSRect common=NSIntersectionRect(r,NSMakeRect(qx,qy,qw,qh));
                if (NSWidth(common)>.9*qw && NSHeight(common)>.68*qh &&
                    NSWidth(r)<qw*1.25 && NSHeight(r)<=qh*1.15) {
                    textOutline=YES;
                    break;
                }
            }
            if (textOutline) continue;
        }
        [out addObject:@{
            @"rect" : [NSValue valueWithRect:NSMakeRect(qx, qy, qw, qh)],
            @"label" : L(@"图形 / 区块", @"Shape / Card"),
            @"meta" : @{@"role" : @"SlideShape"},
            @"is_visual" : @YES,
        }];
    }
    return out;
}

#include "LiveSelection.inc"

- (NSRect)selectRegionForApp:(NSRunningApplication *)targetApp
                        info:(NSMutableDictionary *)info
                  allowHover:(BOOL)allowHover {
    NSArray<NSScreen *> *screens = NSScreen.screens;
    if (!screens.count)
        return NSZeroRect;

    AXUIElementRef targetEl = NULL;
    NSRect winQuartz = NSZeroRect;
    BOOL canInspect = allowHover && targetApp && !targetApp.terminated && AXIsProcessTrusted();
    BOOL enabledEnhanced = NO;
    if (canInspect) {
        targetEl = AXUIElementCreateApplication(targetApp.processIdentifier);
        if (isWebCapableBundle(targetApp.bundleIdentifier)) {
            id prevEnh = axAttr(targetEl, CFSTR("AXEnhancedUserInterface"));
            if (![prevEnh boolValue]) {
                AXUIElementSetAttributeValue(targetEl, CFSTR("AXEnhancedUserInterface"),
                                             kCFBooleanTrue);
                enabledEnhanced = YES;
            }
        }
        id win = axAttr(targetEl, kAXFocusedWindowAttribute);
        if (win)
            axRect((__bridge AXUIElementRef)win, &winQuartz);
    }

    NSDictionary<NSNumber *, NSImage *> *frozenMap = info[@"_frozen_map"];
    NSImage *frozenImg = info[@"_frozen_img"];
    NSScreen *frozenScreen = info[@"_frozen_screen"];
    BOOL preferVisualSlide = isCanvasSlideApp(targetApp.bundleIdentifier);
    BOOL hasVisualFallback = allowHover && (frozenMap.count > 0 || (frozenImg != nil && frozenScreen != nil));
    NSString *hintStr =
        (canInspect || hasVisualFallback)
            ? L(@"悬停点选元素 · Tab/滚轮 扩父级 · Space 选整窗 · C 复制色值 · Esc 取消",
                @"Hover & click element · Tab/Scroll expand · Space window · C copy color · Esc cancels")
            : (allowHover
                   ? L(@"拖拽框选区域 · C 复制色值 · Esc 取消",
                       @"Drag to select region · C copy color · Esc cancels")
                   : L(@"拖拽框选要录屏的区域（至少 20×20） · Space 选整窗 · Esc 取消",
                       @"Drag region to record (min 20×20) · Space window · Esc cancels"));

    if ([info[@"_verifying"] boolValue]) hintStr = L(@"重新框选原来的区域 · 保持相同比例 · Esc 取消", @"Select the original area with the same proportions · Esc cancels");
    NSMutableArray<SelectionPanel *> *panels = [NSMutableArray array];
    NSMutableArray<Shade *> *shades = [NSMutableArray array];
    for (NSScreen *s in screens) {
        SelectionPanel *p = [[SelectionPanel alloc] initWithContentRect:s.frame
                                                              styleMask:NSWindowStyleMaskBorderless
                                                                backing:NSBackingStoreBuffered
                                                                  defer:NO];
        p.level = NSScreenSaverWindowLevel;
        p.collectionBehavior =
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
        p.opaque = NO;
        p.backgroundColor = NSColor.clearColor;
        p.acceptsMouseMovedEvents = YES;
        NSView *container = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, s.frame.size.width, s.frame.size.height)];
        Shade *sh = [[Shade alloc] initWithFrame:container.bounds];
        NSNumber *dnum = s.deviceDescription[@"NSScreenNumber"];
        NSImage *sFrozen = (dnum ? frozenMap[dnum] : nil) ?: (frozenScreen == s ? frozenImg : nil);
        if (sFrozen) {
            CGImageRef fcg = [sFrozen CGImageForProposedRect:NULL context:nil hints:nil];
            if (fcg) {
                NSView *bgLayerView = [[NSView alloc] initWithFrame:container.bounds];
                bgLayerView.wantsLayer = YES;
                bgLayerView.layer.contents = (__bridge id)fcg;
                bgLayerView.layer.contentsGravity = kCAGravityResizeAspectFill;
                [container addSubview:bgLayerView];
                sh.backdropCG = fcg;
            }
            sh.backdrop = sFrozen;
        }
        sh.hintText = hintStr;
        [container addSubview:sh];
        p.contentView = container;
        [panels addObject:p];
        [shades addObject:sh];
    }

    NSUInteger activeIdx = 0;
    for (NSUInteger i = 0; i < screens.count; i++) {
        if (NSPointInRect(NSEvent.mouseLocation, screens[i].frame)) {
            activeIdx = i;
            break;
        }
    }
    for (NSUInteger i = 0; i < panels.count; i++) {
        if (i != activeIdx)
            [panels[i] orderFrontRegardless];
    }
    [panels[activeIdx] makeKeyAndOrderFront:nil];
    [NSCursor.crosshairCursor push];
    if (allowHover && shades[activeIdx].backdrop) {
        shades[activeIdx].showLoupe = YES;
        [shades[activeIdx]
            updateSampleAtLocalPoint:[panels[activeIdx] convertPointFromScreen:NSEvent.mouseLocation]];
        [shades[activeIdx] setNeedsDisplay:YES];
    }

    CGFloat primaryTop = NSMaxY(screens.firstObject.frame);
    NSPoint startScreen = NSZeroPoint;
    NSUInteger dragPanelIdx = activeIdx;
    NSRect result = NSZeroRect;
    __block NSArray<NSDictionary *> *hoverChain = nil;
    __block NSUInteger hoverDepth = 0;
    __block BOOL dragging = NO;
    BOOL movedEnough = NO;

    // Async coalesced AX + Apple Vision slide-element hover state (0 ms Main Thread stall!)
    __block BOOL axProbeClosed = NO;
    __block BOOL axProbeBusy = NO;
    __block BOOL axHasPending = NO;
    __block NSPoint axPendingQuartz = NSZeroPoint;
    __block NSArray<NSDictionary *> *axLatestResult = nil;
    __block BOOL axHasResult = NO;
    __block NSArray<NSDictionary *> *visualElements = nil;
    dispatch_queue_t hoverQ = self.hoverAxQueue ?: dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);

    // Kick off on-device Apple Vision slide/canvas element detection (~35 ms) in parallel!
    if (hasVisualFallback && shades[activeIdx].backdropCG) {
        CGImageRef scanCG = CGImageRetain(shades[activeIdx].backdropCG);
        NSRect scanScreenFrame = screens[activeIdx].frame;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
          NSArray<NSDictionary *> *built =
              arBuildVisualElements(scanCG, scanScreenFrame, primaryTop, winQuartz, YES);
          CGImageRelease(scanCG);
          dispatch_async(dispatch_get_main_queue(), ^{
            if (axProbeClosed || !built.count)
                return;
            visualElements = built;
            if (!dragging) {
                NSPoint spNow = NSEvent.mouseLocation;
                axPendingQuartz = NSMakePoint(spNow.x, primaryTop - spNow.y);
                axHasPending = YES;
                [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
                                                    location:NSZeroPoint
                                               modifierFlags:0
                                                   timestamp:0
                                                windowNumber:0
                                                     context:nil
                                                     subtype:78
                                                       data1:0
                                                       data2:0]
                         atStart:NO];
            }
          });
        });
    }

    __block void (^kickHoverProbe)(void);
    __weak __block void (^weakKickHoverProbe)(void);
    kickHoverProbe = ^{
      if (axProbeClosed || axProbeBusy || !axHasPending)
          return;
      if (!targetEl && !visualElements.count)
          return;
      axProbeBusy = YES;
      axHasPending = NO;
      NSPoint qPt = axPendingQuartz;
      NSArray<NSDictionary *> *visSnap = visualElements;
      AXUIElementRef retainedEl = targetEl ? (AXUIElementRef)CFRetain(targetEl) : NULL;
      dispatch_async(hoverQ, ^{
        NSArray<NSDictionary *> *axFound =
            retainedEl ? inspectElementChainAt(retainedEl, qPt, winQuartz) : nil;
        if (retainedEl)
            CFRelease(retainedEl);
        NSArray *merged = arLiveCandidates(axFound,visSnap,qPt,winQuartz,preferVisualSlide);
        dispatch_async(dispatch_get_main_queue(), ^{
          axProbeBusy = NO;
          if (axProbeClosed)
              return;
          axLatestResult = merged;
          axHasResult = YES;
          [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
                                              location:NSZeroPoint
                                         modifierFlags:0
                                             timestamp:0
                                          windowNumber:0
                                               context:nil
                                               subtype:77
                                                 data1:0
                                                 data2:0]
                   atStart:NO];
          void (^strongKick)(void) = weakKickHoverProbe;
          if (axHasPending && !dragging && strongKick)
              strongKick();
        });
      });
    };
    weakKickHoverProbe = kickHoverProbe;

    void (^applyHoverVisual)(void) = ^{
      NSDictionary *curHover =
          (hoverChain.count && hoverDepth < hoverChain.count) ? hoverChain[hoverDepth] : nil;
      for (NSUInteger i = 0; i < shades.count; i++) {
          Shade *sh = shades[i];
          if (curHover) {
              NSRect qr = [curHover[@"rect"] rectValue];
              NSRect ar = NSMakeRect(qr.origin.x, primaryTop - NSMaxY(qr), qr.size.width,
                                     qr.size.height);
              NSRect localR = NSIntersectionRect([panels[i] convertRectFromScreen:ar], sh.bounds);
              if (!NSIsEmptyRect(localR)) {
                  sh.hoverRect = localR;
                  NSString *lbl = curHover[@"label"] ?: @"";
                  if (hoverChain.count > 1)
                      lbl = [NSString stringWithFormat:@"%@  [%lu/%lu]", lbl,
                                                       (unsigned long)(hoverDepth + 1),
                                                       (unsigned long)hoverChain.count];
                  sh.hoverLabel = lbl;
              } else {
                  sh.hoverRect = NSZeroRect;
                  sh.hoverLabel = nil;
              }
          } else {
              sh.hoverRect = NSZeroRect;
              sh.hoverLabel = nil;
          }
          [sh setNeedsDisplay:YES];
      }
    };

    __block BOOL cancelledByDeactivate = NO;
    id resignObs = [NSNotificationCenter.defaultCenter
        addObserverForName:NSApplicationDidResignActiveNotification
                    object:NSApp
                     queue:NSOperationQueue.mainQueue
                usingBlock:^(NSNotification *note) {
                  cancelledByDeactivate = YES;
                  [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
                                                      location:NSZeroPoint
                                                 modifierFlags:0
                                                     timestamp:0
                                                  windowNumber:0
                                                       context:nil
                                                       subtype:0
                                                         data1:0
                                                         data2:0]
                           atStart:YES];
                }];

    CGFloat scrollAccum = 0.0;
    while (YES) {
        NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny
                                        untilDate:NSDate.distantFuture
                                           inMode:NSDefaultRunLoopMode
                                          dequeue:YES];
        if (cancelledByDeactivate)
            break;
        if (e.type == NSEventTypeApplicationDefined && e.subtype == 77) {
            if (!dragging && axHasResult) {
                axHasResult = NO;
                hoverChain = axLatestResult;
                hoverDepth = 0;
                scrollAccum = 0.0;
                applyHoverVisual();
            }
            continue;
        }
        if (e.type == NSEventTypeApplicationDefined && e.subtype == 78) {
            if (!dragging)
                kickHoverProbe();
            continue;
        }
        if ((e.type == NSEventTypeKeyDown && e.keyCode == kVK_Escape) ||
            e.type == NSEventTypeRightMouseDown)
            break;

        if (e.type == NSEventTypeScrollWheel && !dragging && (canInspect || visualElements.count) &&
            hoverChain.count > 1) {
            scrollAccum += e.scrollingDeltaY;
            if (scrollAccum >= 6.0) {
                scrollAccum = 0.0;
                if (hoverDepth + 1 < hoverChain.count) {
                    hoverDepth++;
                    applyHoverVisual();
                }
            } else if (scrollAccum <= -6.0) {
                scrollAccum = 0.0;
                if (hoverDepth > 0) {
                    hoverDepth--;
                    applyHoverVisual();
                }
            }
            continue;
        }

        if (e.type == NSEventTypeKeyDown && !dragging) {
            NSEventModifierFlags mods =
                e.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
            if (e.keyCode == kVK_ANSI_C && allowHover &&
                (mods & (NSEventModifierFlagControl | NSEventModifierFlagOption |
                         NSEventModifierFlagCommand)) == 0) {
                for (Shade *sh in shades) {
                    if (sh.showLoupe && sh.cursorHex.length) {
                        [NSPasteboard.generalPasteboard clearContents];
                        [NSPasteboard.generalPasteboard setString:sh.cursorHex
                                                          forType:NSPasteboardTypeString];
                        sh.hudToast = [NSString stringWithFormat:L(@"已复制色值 %@", @"Copied color %@"), sh.cursorHex];
                        [sh display];
                        break;
                    }
                }
                continue;
            }
            if ((canInspect || visualElements.count) && hoverChain.count > 1 &&
                (e.keyCode == kVK_Tab || e.keyCode == kVK_UpArrow || e.keyCode == kVK_DownArrow)) {
                BOOL shift = (e.modifierFlags & NSEventModifierFlagShift) != 0;
                if (e.keyCode == kVK_Tab) {
                    if (!shift)
                        hoverDepth = (hoverDepth + 1) % hoverChain.count;
                    else
                        hoverDepth = (hoverDepth == 0) ? (hoverChain.count - 1) : (hoverDepth - 1);
                } else if (e.keyCode == kVK_UpArrow && hoverDepth + 1 < hoverChain.count) {
                    hoverDepth++;
                } else if (e.keyCode == kVK_DownArrow && hoverDepth > 0) {
                    hoverDepth--;
                }
                applyHoverVisual();
                continue;
            }
            if (e.keyCode == kVK_Space && !NSIsEmptyRect(winQuartz)) {
                result = NSIntegralRect(winQuartz);
                if (info) {
                    info[@"kind"] = @"desktop_window";
                    NSRect winAppKit =
                        NSMakeRect(result.origin.x, primaryTop - NSMaxY(result),
                                   result.size.width, result.size.height);
                    NSUInteger bestIdx = activeIdx;
                    CGFloat bestArea = -1;
                    for (NSUInteger i = 0; i < screens.count; i++) {
                        NSRect inter = NSIntersectionRect(screens[i].frame, winAppKit);
                        CGFloat area = inter.size.width * inter.size.height;
                        if (area > bestArea) {
                            bestArea = area;
                            bestIdx = i;
                        }
                    }
                    NSScreen *ws = screens[bestIdx];
                    Shade *wsh = shades[bestIdx];
                    info[@"_drag_scale"] = @(ws.backingScaleFactor);
                    NSRect localR =
                        NSIntersectionRect([panels[bestIdx] convertRectFromScreen:winAppKit],
                                           wsh.bounds);
                    if (!allowHover) {
                        if (ws.deviceDescription[@"NSScreenNumber"])
                            info[@"_display_id"] = ws.deviceDescription[@"NSScreenNumber"];
                        if (!NSIsEmptyRect(localR))
                            info[@"_crop_rect"] = [NSValue valueWithRect:localR];
                    } else if (wsh.backdrop && !NSIsEmptyRect(localR)) {
                        NSImage *cropped = cropShadeLocalRect(wsh, localR);
                        if (cropped)
                            info[@"_cropped_img"] = cropped;
                    }
                }
                break;
            }
        }

        if (e.type == NSEventTypeMouseMoved && !dragging) {
            NSPoint sp = NSEvent.mouseLocation;
            if (allowHover) {
                for (NSUInteger i = 0; i < shades.count; i++) {
                    Shade *sh = shades[i];
                    if (sh.backdrop && NSPointInRect(sp, screens[i].frame)) {
                        sh.showLoupe = YES;
                        sh.hudToast = nil;
                        [sh updateSampleAtLocalPoint:[panels[i] convertPointFromScreen:sp]];
                        [sh setNeedsDisplay:YES];
                    } else if (sh.showLoupe) {
                        sh.showLoupe = NO;
                        [sh setNeedsDisplay:YES];
                    }
                }
            }
            if (canInspect || visualElements.count) {
                axPendingQuartz = NSMakePoint(sp.x, primaryTop - sp.y);
                axHasPending = YES;
                kickHoverProbe();
            }
        } else if (e.type == NSEventTypeLeftMouseDown) {
            NSUInteger pIdx = e.window ? [panels indexOfObject:(SelectionPanel *)e.window] : activeIdx;
            if (pIdx == NSNotFound)
                pIdx = activeIdx;
            dragPanelIdx = pIdx;
            startScreen = [panels[dragPanelIdx] convertPointToScreen:e.locationInWindow];
            if (info && shades[dragPanelIdx].cursorHex.length)
                info[@"cursor_hex"] = shades[dragPanelIdx].cursorHex;
            dragging = YES;
            movedEnough = NO;
            if ((canInspect || visualElements.count) && !hoverChain.count) {
                NSPoint clickQ = NSMakePoint(startScreen.x, primaryTop - startScreen.y);
                NSArray<NSDictionary *> *axClick =
                    canInspect ? inspectElementChainAt(targetEl, clickQ, winQuartz) : nil;
                hoverChain = arLiveCandidates(axClick,visualElements,clickQ,winQuartz,preferVisualSlide);
                hoverDepth = 0;
            }
        } else if (dragging &&
                   (e.type == NSEventTypeLeftMouseDragged || e.type == NSEventTypeLeftMouseUp)) {
            SelectionPanel *dp = panels[dragPanelIdx];
            NSScreen *ds = screens[dragPanelIdx];
            Shade *dsh = shades[dragPanelIdx];
            NSPoint endScreen = e.window ? [e.window convertPointToScreen:e.locationInWindow]
                                         : [dp convertPointToScreen:e.locationInWindow];
            NSPoint sLocal = [dp convertPointFromScreen:startScreen];
            NSPoint eLocal = [dp convertPointFromScreen:endScreen];
            eLocal.x = MAX(0, MIN(eLocal.x, ds.frame.size.width));
            eLocal.y = MAX(0, MIN(eLocal.y, ds.frame.size.height));
            CGFloat dist = hypot(eLocal.x - sLocal.x, eLocal.y - sLocal.y);
            if (dist >= 6.0)
                movedEnough = YES;

            if (movedEnough) {
                for (NSUInteger i = 0; i < shades.count; i++) {
                    shades[i].hoverRect = NSZeroRect;
                    shades[i].hoverLabel = nil;
                    if (i != dragPanelIdx) {
                        shades[i].hole = NSZeroRect;
                        [shades[i] setNeedsDisplay:YES];
                    }
                }
                dsh.hole = NSMakeRect(MIN(sLocal.x, eLocal.x), MIN(sLocal.y, eLocal.y),
                                      fabs(sLocal.x - eLocal.x), fabs(sLocal.y - eLocal.y));
                [dsh setNeedsDisplay:YES];
            }

            if (e.type == NSEventTypeLeftMouseUp) {
                if (info)
                    info[@"_drag_scale"] = @(ds.backingScaleFactor);
                if (movedEnough) {
                    NSPoint clampedEnd = [dp convertPointToScreen:eLocal];
                    result = region(startScreen, clampedEnd, primaryTop);
                    if (info) {
                        info[@"kind"] = @"desktop_region";
                        if (!allowHover) {
                            if (ds.deviceDescription[@"NSScreenNumber"])
                                info[@"_display_id"] = ds.deviceDescription[@"NSScreenNumber"];
                            info[@"_crop_rect"] = [NSValue valueWithRect:dsh.hole];
                        } else {
                            NSImage *cropped = cropShadeLocalRect(dsh, dsh.hole);
                            if (cropped)
                                info[@"_cropped_img"] = cropped;
                        }
                    }
                } else if (hoverChain.count && hoverDepth < hoverChain.count) {
                    NSDictionary *picked = hoverChain[hoverDepth];
                    NSRect qr = NSIntegralRect([picked[@"rect"] rectValue]);
                    result = qr;
                    if (info) {
                        info[@"kind"] = @"desktop_element";
                        if (picked[@"meta"])
                            info[@"element"] = picked[@"meta"];
                        if (picked[@"label"])
                            info[@"element_label"] = picked[@"label"];
                        if (picked[@"url"])
                            info[@"url"] = picked[@"url"];
                        if ([picked[@"is_visual"] boolValue] && [picked[@"text"] length])
                            info[@"ocr_text"] = picked[@"text"];
                        if (dsh.backdrop) {
                            NSRect ar = NSMakeRect(qr.origin.x, primaryTop - NSMaxY(qr),
                                                   qr.size.width, qr.size.height);
                            NSRect lr = NSIntersectionRect([dp convertRectFromScreen:ar], dsh.bounds);
                            NSImage *cropped = cropShadeLocalRect(dsh, lr);
                            if (cropped)
                                info[@"_cropped_img"] = cropped;
                        }
                    }
                }
                break;
            }
        } else {
            [NSApp sendEvent:e];
        }
    }
    axProbeClosed = YES;
    kickHoverProbe = nil;
    [NSNotificationCenter.defaultCenter removeObserver:resignObs];

    if (info && !NSIsEmptyRect(result) && !NSIsEmptyRect(winQuartz)) {
        info[@"window_rect"] = @[
            @(winQuartz.origin.x), @(winQuartz.origin.y), @(winQuartz.size.width),
            @(winQuartz.size.height)
        ];
        CGFloat rx = MAX(0, MIN(1, (result.origin.x - winQuartz.origin.x) / MAX(1, winQuartz.size.width)));
        CGFloat ry = MAX(0, MIN(1, (result.origin.y - winQuartz.origin.y) / MAX(1, winQuartz.size.height)));
        CGFloat rw = MAX(0, MIN(1, result.size.width / MAX(1, winQuartz.size.width)));
        CGFloat rh = MAX(0, MIN(1, result.size.height / MAX(1, winQuartz.size.height)));
        info[@"relative_box"] = @[ @(rx), @(ry), @(rw), @(rh) ];
    }

    if (targetEl) {
        if (enabledEnhanced) {
            AXUIElementSetAttributeValue(targetEl, CFSTR("AXEnhancedUserInterface"),
                                         kCFBooleanFalse);
        }
        CFRelease(targetEl);
    }
    [NSCursor pop];
    for (SelectionPanel *p in panels)
        [p orderOut:nil];
    return result;
}

- (void)sendQueue:(id)sender {
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil];
    if (self.recPrepActive) [self cancelRecordingPrep:nil];
    if (self.binding || self.sending || !self.queue.count) return;
    NSArray *batch = [self matchingQueue:YES];
    if (!batch.count) {
        alert(L(@"当前对话没有待发项", @"Nothing queued for this conversation"),
              L(@"请切回批注旁标明的接收者。", @"Select the receiver shown on the queued item."));
        return;
    }
    [self.queueWindow orderOut:nil];
    if (batch.firstObject[@"request_id"]) [self checkPreviousSubmission:batch];
    else [self dispatchItems:batch];
}

- (void)dispatchItems:(NSArray<NSMutableDictionary *> *)items {
    [self dispatchItems:items forceCopy:NO];
}

- (void)dispatchItems:(NSArray<NSMutableDictionary *> *)items forceCopy:(BOOL)forceCopy {
    if (!items.count || self.sending || self.binding)
        return;
    NSString *previous = forceCopy ? nil : items.firstObject[@"request_id"];
    for (NSDictionary *item in items) {
        if (item[@"media_missing"] && !previous) {
            alert(L(@"附件缺失", @"Missing attachment"), L(@"部分文件不可用，批次已保留。请恢复文件后重启，或在队列中移除。", @"The batch is still queued. Restore the files and restart, or remove it from the queue."));
            return;
        }
        NSString *itemRid = [item[@"review_context"][@"review_id"] isKindOfClass:NSString.class]
                                ? item[@"review_context"][@"review_id"]
                                : @"";
        if (!forceCopy && (![item[@"target"] isEqual:[self currentDestination]] ||
            ![itemRid isEqual:[self currentReviewId]] ||
            (previous ? ![previous isEqual:item[@"request_id"]] : item[@"request_id"] != nil))) {
            alert(L(@"批次已变化", @"Batch changed"), L(@"请分别发送待确认的批次和新批注。", @"Retry the previous batch separately from new notes."));
            return;
        }
    }
    BOOL linked = !forceCopy && [self currentDestination].length>0;
    NSString *request = previous ?: NSUUID.UUID.UUIDString;
    NSMutableArray *copies = [NSMutableArray array];
    for (NSMutableDictionary *item in items) {
        if (!forceCopy) {
            if (!item[@"media_id"]) item[@"media_id"] = NSUUID.UUID.UUIDString;
            item[@"request_id"] = request;
            if ([self.queue indexOfObjectIdenticalTo:item] == NSNotFound) [self.queue addObject:item];
        }
    }
    if (!forceCopy && ![self saveQueueToDisk]) {
        if (!previous)
            for (NSMutableDictionary *item in items) [item removeObjectForKey:@"request_id"];
        [self updateBadgeTitle];
        return;
    }
    for (NSMutableDictionary *item in items) {
        NSMutableDictionary *copy=[item mutableCopy];
        if (forceCopy) copy[@"target"]=@"";
        [copies addObject:copy];
    }
    NSMutableDictionary *payload = [@{@"target": forceCopy ? @"" : [self currentDestination],
                                        @"items": copies, @"request_id": request} mutableCopy];

    if (previous && self.queueReceipts[previous][@"batch"])
        payload[@"receipt_only"]=@YES;
    if (!linked) payload[@"copy_markdown"]=@YES;
    self.sending = YES;
    [self updateBadgeTitle];
    [self syncFloatingDock];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      for (NSMutableDictionary *entry in copies) @autoreleasepool {
          if (payload[@"receipt_only"] || [entry[@"evidence_reviewed"] boolValue] || [entry[@"minimal"] boolValue] || entry[@"masks"]) continue;
          if (entry[@"ocr_text"] || entry[@"video_path"] || (!entry[@"png"] && !entry[@"stored_image"]))
              continue;
          NSDictionary *el = entry[@"element"];
          if (el[@"text"] || el[@"title"])
              continue;
          NSData *raw = entry[@"stored_image"] ? arReadQueueImage(entry,NO) :
              [[NSData alloc] initWithBase64EncodedString:entry[@"png"] options:0];
          NSImage *im = raw ? [[NSImage alloc] initWithData:raw] : nil;
          NSString *ocr = ocrTextForImage(im);
          if (ocr.length)
              entry[@"ocr_text"] = ocr;
      }
      NSDictionary *reply = [self bridge:payload];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.sending = NO;
        self.busy = YES;
        [self updateBadgeTitle];
        if (reply[@"markdown"] || reply[@"message"])
            self.lastSentMarkdown = reply[@"markdown"] ?: reply[@"message"];
        if (reply[@"message"]) [self clearDraftFor:items.lastObject];
        if (reply[@"message"] && !forceCopy) {
            [self discardQueueEntries:items];
            [self updateBadgeTitle];
        }
        if (!reply[@"message"]) {
            alert(L(@"提交未完成", @"Submission incomplete"),
                  reply[@"error"] ?: L(@"请在队列中核对后重试。", @"Check the queue before retrying."));
        } else if (!linked) {
            [NSPasteboard.generalPasteboard clearContents];
            [NSPasteboard.generalPasteboard setString:self.lastSentMarkdown forType:NSPasteboardTypeString];
            if (reply[@"review_id"]) {
                self.hasUnverifiedDesktopBatch = YES;
                [self ensureVerifyPollTimer];
                [self ensureReviewPollTimer];
                [self flashDockToast:L(@"✓ 已提交审阅并复制 MD", @"✓ Submitted & Copied MD")];
            } else {
                [self flashDockToast:L(@"✓ 已复制 MD", @"✓ Copied MD")];
            }
        } else if (![@[@"sent",@"queued",@"launched",@"received"] containsObject:reply[@"delivery"] ?: @""]) {
            NSAlert *notice=arMakeAlert();
            notice.messageText=[reply[@"delivery"] isEqual:@"blocked"] ?
                L(@"未发出，批注已保存", @"Not sent. Feedback saved.") :
                L(@"投递还未确认", @"Delivery not yet confirmed");
            notice.informativeText=reply[@"delivery_error"] ?: L(@"先核对原对话，再决定是否重试。", @"Check the original chat before retrying.");
            [notice addButtonWithTitle:L(@"查看记录", @"View in History")];
            [notice addButtonWithTitle:L(@"关闭", @"Close")];
            if ([notice runModal]==NSAlertFirstButtonReturn) {
                self.busy=NO;
                [self showClient:nil];
                [self showHistory:reply[@"id"]];
            }
        } else {
            NSString *destLabel =
                (self.activeReview && [self.activeReview[@"agent_label"] length])
                    ? self.activeReview[@"agent_label"]
                    : self.label;
            NSString *sentToast =
                destLabel.length ? [NSString stringWithFormat:L(@"✓ 已发给 %@", @"✓ Sent to %@"),
                                                              destLabel]
                                 : L(@"✓ 已发送", @"✓ Sent");
            if ([reply[@"delivery"] isEqual:@"received"]) sentToast = L(@"✓ 已确认收到批注",@"✓ Feedback received");
            if ([reply[@"delivery"] isEqual:@"launched"]) sentToast = L(@"已启动终端 · 等待接收", @"Terminal opened · Awaiting receipt");
            if ([reply[@"delivery"] isEqual:@"queued"]) sentToast=L(@"已排队 · 等待处理",@"Queued · Awaiting processing");
            NSInteger tokSaved = [reply[@"tokens_saved"] integerValue];
            if (tokSaved >= 200) {
                NSString *tokStr = tokSaved >= 1000
                                       ? [NSString stringWithFormat:@"%.1fK", tokSaved / 1000.0]
                                       : [NSString stringWithFormat:@"%ld", (long)tokSaved];
                sentToast = [NSString stringWithFormat:@"%@ · ≈ −%@ tok", sentToast, tokStr];
            }
            self.hasUnverifiedDesktopBatch = YES;
            [self ensureVerifyPollTimer];
            if (self.activeReview) [self ensureReviewPollTimer];
            [self flashDockToast:sentToast];
        }
        self.busy = NO;
        [self syncFloatingDock];
      });
    });
}

- (void)selectMarkupToolIndex:(NSInteger)idx {
    [self.activeCanvas commitInlineText];
    self.activeCanvas.tool = (ARMarkupTool)idx;
    for (ARActionButton *b in self.markupToolBtns) {
        b.activeState = (b.tag == idx);
        [b setNeedsDisplay:YES];
    }
    [self.activeCanvas.window invalidateCursorRectsForView:self.activeCanvas];
}
- (void)markupToolChanged:(NSButton *)btn {
    [self selectMarkupToolIndex:btn.tag];
}
- (void)markupColorChanged:(ARSwatchButton *)btn {
    NSArray<NSColor *> *palette = markupPalette();
    if (btn.tag >= 0 && btn.tag < (NSInteger)palette.count) {
        self.activeCanvas.strokeColor = palette[btn.tag];
        for (ARSwatchButton *b in self.colorSwatchBtns) {
            b.selectedSwatch = (b.tag == btn.tag);
            [b setNeedsDisplay:YES];
        }
    }
}
- (void)markupUndo:(id)sender {
    [self.activeCanvas undoLast];
}
- (void)markupRedo:(id)sender {
    [self.activeCanvas redoLast];
}
- (void)cycleMarkupStrokeWeight:(id)sender {
    static const CGFloat kWeights[] = {0.72, 1.0, 1.48};
    static NSString *const kLabels[] = {@"S", @"M", @"L"};
    self.composeStrokeIndex = (self.composeStrokeIndex + 1) % 3;
    self.activeCanvas.strokeWeight = kWeights[self.composeStrokeIndex];
    if (self.composeStrokeBtn) {
        self.composeStrokeBtn.title = kLabels[self.composeStrokeIndex];
        [self.composeStrokeBtn setNeedsDisplay:YES];
    }
    arHaptic(NSHapticFeedbackPatternAlignment);
}
- (void)markupClear:(id)sender {
    [self.activeCanvas clearAll];
}
- (void)markupZoomIn:(id)sender {
    [self.activeCanvas zoomIn];
}
- (void)markupZoomOut:(id)sender {
    [self.activeCanvas zoomOut];
}
- (void)markupZoomReset:(id)sender {
    [self.activeCanvas resetZoom];
}
- (void)syncComposeZoomHud {
    ARMarkupCanvas *canvas = self.activeCanvas;
    if (!canvas)
        return;
    CGFloat z = canvas.zoomScale > 0 ? canvas.zoomScale : 1.0;
    NSInteger pct = (NSInteger)llround(z * 100.0);
    if (self.composeZoomResetBtn) {
        self.composeZoomResetBtn.title = [NSString stringWithFormat:@"%ld%%", (long)pct];
        self.composeZoomResetBtn.activeState = fabs(z - 1.0) > 0.01;
        [self.composeZoomResetBtn setNeedsDisplay:YES];
    }
    if (self.composeZoomOutBtn) {
        self.composeZoomOutBtn.enabled = z > kARMarkupMinZoom + 0.01;
        [self.composeZoomOutBtn setNeedsDisplay:YES];
    }
    if (self.composeZoomInBtn) {
        self.composeZoomInBtn.enabled = z < kARMarkupMaxZoom - 0.01;
        [self.composeZoomInBtn setNeedsDisplay:YES];
    }
}
- (void)toggleComposeExpand:(id)sender {
    ComposePanel *panel = self.composePanel;
    if (!panel)
        return;
    NSScreen *scr = panel.screen ?: NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSRect vis = scr ? scr.visibleFrame : NSMakeRect(0, 0, 1440, 900);
    if (!self.composeExpanded) {
        self.composeNormalFrame = panel.frame;
        CGFloat ew = MAX(720, MIN(1080, floor(vis.size.width * 0.86)));
        CGFloat eh = MAX(640, MIN(860, floor(vis.size.height * 0.88)));
        NSRect target = NSMakeRect(floor(vis.origin.x + (vis.size.width - ew) * 0.5),
                                   floor(vis.origin.y + (vis.size.height - eh) * 0.52), ew, eh);
        self.composeExpanded = YES;
        [panel setFrame:target display:YES animate:YES];
    } else {
        self.composeExpanded = NO;
        NSRect target = NSIsEmptyRect(self.composeNormalFrame)
                            ? NSMakeRect(floor(vis.origin.x + (vis.size.width - 700) * 0.5),
                                         floor(vis.origin.y + (vis.size.height - 620) * 0.52), 700, 620)
                            : self.composeNormalFrame;
        [panel setFrame:target display:YES animate:YES];
    }
    if (self.composeExpandBtn) {
        self.composeExpandBtn.symbolName =
            self.composeExpanded ? @"arrow.down.right.and.arrow.up.left"
                                 : @"arrow.up.left.and.arrow.down.right";
        self.composeExpandBtn.activeState = self.composeExpanded;
        self.composeExpandBtn.toolTip =
            self.composeExpanded ? L(@"还原窗口大小", @"Restore window size")
                                 : L(@"展开大画布便于细致标注", @"Expand canvas for detailed markup");
        [self.composeExpandBtn setNeedsDisplay:YES];
    }
    [self layoutComposePanel];
}
- (void)layoutComposePanel {
    ComposePanel *panel = self.composePanel;
    if (!panel || !panel.contentView)
        return;
    NSSize sz = panel.contentView.bounds.size;
    CGFloat W = sz.width, H = sz.height;
    if (W < 400 || H < 360)
        return;
    self.composePanelWidth = W;

    if (self.composeBadge)
        self.composeBadge.frame = NSMakeRect(20, H - 52, 30, 30);
    if (self.composeTitleLabel)
        self.composeTitleLabel.frame = NSMakeRect(58, H - 40, 240, 20);
    if (self.composeReceiverBtn) {
        CGFloat bw = self.composeReceiverBtn.frame.size.width;
        self.composeReceiverBtn.frame = NSMakeRect(W - bw - 20, H - 48, bw, 24);
    }
    if (self.composeSubLabel) {
        CGFloat rightX = self.composeReceiverBtn ? self.composeReceiverBtn.frame.origin.x : (W - 20);
        self.composeSubLabel.frame = NSMakeRect(58, H - 56, MAX(80, rightX - 68), 15);
    }

    CGFloat tbW = W - 40;
    CGFloat pracShift = (self.composeCopyImgBtn && self.composeCopyImgBtn.hidden) ? 28.0 : 0.0;
    if (self.composeToolBar)
        self.composeToolBar.frame = NSMakeRect(20, H - 102, tbW, 38);
    if (self.composeToolSep1)
        self.composeToolSep1.frame = NSMakeRect(tbW - 287 + pracShift, 9, 1, 20);
    CGFloat sx = tbW - 280 + pracShift;
    for (NSButton *sb in self.colorSwatchBtns) {
        sb.frame = NSMakeRect(sx, 9.5, 19, 19);
        sx += 20;
    }
    if (self.composeStrokeBtn)
        self.composeStrokeBtn.frame = NSMakeRect(tbW - 156 + pracShift, 7, 24, 24);
    if (self.composeToolSep2)
        self.composeToolSep2.frame = NSMakeRect(tbW - 126 + pracShift, 9, 1, 20);
    if (self.composeCopyImgBtn)
        self.composeCopyImgBtn.frame = NSMakeRect(tbW - 119, 5, 26, 28);
    if (self.composeUndoBtn)
        self.composeUndoBtn.frame = NSMakeRect(tbW - 91, 5, 26, 28);
    if (self.composeRedoBtn)
        self.composeRedoBtn.frame = NSMakeRect(tbW - 63, 5, 26, 28);
    if (self.composeClearBtn)
        self.composeClearBtn.frame = NSMakeRect(tbW - 35, 5, 26, 28);

    CGFloat canvasH = MAX(180, H - 322);
    if (self.composePreviewFrame)
        self.composePreviewFrame.frame = NSMakeRect(20, 210, tbW, canvasH);
    if (self.activeCanvas)
        self.activeCanvas.frame = NSMakeRect(0, 0, tbW, canvasH);
    if (self.composeZoomHud) {
        CGFloat hudW = self.composeZoomHud.frame.size.width;
        CGFloat hudH = self.composeZoomHud.frame.size.height;
        self.composeZoomHud.frame = NSMakeRect(tbW - hudW - 10, 10, hudW, hudH);
    }

    if (self.composeSourceBtn) {
        CGFloat availW = MAX(136, (W - 20) - (self.composeChipsMaxX + 4));
        CGFloat pw = MIN(availW, self.composeSourceBtn.frame.size.width);
        self.composeSourceBtn.frame = NSMakeRect(W - 20 - pw, 174, pw, 24);
    }

    if (self.composeFieldBox)
        self.composeFieldBox.frame = NSMakeRect(20, 76, W - 40, 88);
    if (self.activeField)
        self.activeField.frame = NSMakeRect(12, 8, W - 64, 72);
    if (self.composeValLabel)
        self.composeValLabel.frame = NSMakeRect(22, 62, W - 44, 14);

    if (self.composeFooter)
        self.composeFooter.frame = NSMakeRect(0, 0, W, 62);
    if (self.composeFooterLine)
        self.composeFooterLine.frame = NSMakeRect(0, 61, W, 1);
    BOOL practicing = [self.composeActiveInfo[@"practice"] boolValue];
    BOOL linked = !practicing && [self currentDestination].length > 0;
    [self reflowComposeFooterForLinked:linked];
}
- (void)windowDidResize:(NSNotification *)note {
    if (note.object == self.composePanel)
        [self layoutComposePanel];
}
- (void)clearComposeState {
    self.composePanel.delegate = nil;
    self.composePanel = nil;
    self.composeBadge = nil;
    self.composeTitleLabel = nil;
    self.composeToolBar = nil;
    self.composeToolSep1 = nil;
    self.composeToolSep2 = nil;
    self.composeStrokeBtn = nil;
    self.composeUndoBtn = nil;
    self.composeRedoBtn = nil;
    self.composeClearBtn = nil;
    self.composePreviewFrame = nil;
    self.composeZoomHud = nil;
    self.composeZoomOutBtn = nil;
    self.composeZoomResetBtn = nil;
    self.composeZoomInBtn = nil;
    self.composeExpandBtn = nil;
    self.composeFieldBox = nil;
    self.composeFooter = nil;
    self.composeFooterLine = nil;
    self.composeExpanded = NO;
    self.composeNormalFrame = NSZeroRect;
    self.activeCanvas = nil;
    self.activeField = nil;
    self.composeValLabel = nil;
    self.composeActiveInfo = nil;
}
- (BOOL)reviewNoteForSecrets {
    NSString *value=self.activeField.stringValue ?: @"";
    NSString *safe=arRedactedText(value);
    if ([value isEqual:safe]) return YES;
    self.activeField.stringValue=safe;
    [self scheduleDraft];
    NSAlert *warning=arMakeAlert();
    warning.messageText=L(@"已隐藏疑似密钥",@"Possible credentials hidden");
    warning.informativeText=L(@"请检查替换后的文字，确认后再提交。",@"Check the edited text before submitting again.");
    [warning addButtonWithTitle:L(@"检查批注",@"Review Note")];
    [warning runModal];
    [self.activeField.window makeFirstResponder:self.activeField];
    return NO;
}

- (BOOL)readyToExport {
    if (self.scanningSecrets || self.pendingSecretRects.count || !self.secretBanner.hidden) {
        self.composeValLabel.stringValue = self.scanningSecrets
            ? L(@"正在检查敏感内容，请稍候", @"Scanning for secrets…")
            : L(@"请先打码，或确认无误后关闭提示", @"Redact or dismiss the warning before sharing");
        NSBeep();
        return NO;
    }
    return YES;
}
- (void)prepareEvidence:(NSMutableDictionary *)info {
    NSMutableArray *masks = [NSMutableArray array];
    for (ARMarkupShape *shape in self.activeCanvas.shapes) {
        if (shape.tool != ARMarkupToolRedact) continue;
        NSPoint a = shape.startNorm, b = shape.endNorm;
        [masks addObject:@[@(MIN(a.x,b.x)), @(1-MAX(a.y,b.y)), @(MAX(a.x,b.x)), @(1-MIN(a.y,b.y))]];
    }
    if (masks.count) info[@"masks"] = masks;
    else [info removeObjectForKey:@"masks"];
    if (masks.count || [info[@"minimal"] boolValue]) {
        [info removeObjectsForKeys:@[@"approved_context", @"element", @"element_label", @"url", @"window", @"document", @"raw_png", @"ocr_text", @"source_candidates", @"source_project", @"cursor_hex"]];
    }
    info[@"safe_queue"] = @YES;
}
- (BOOL)prepareBaseline:(NSMutableDictionary *)info mode:(NSString *)mode {
    [info removeObjectsForKeys:@[@"safe_baseline_png", @"raw_png"]];
    BOOL hasMarkup = NO;
    for (ARMarkupShape *shape in self.activeCanvas.shapes)
        if (shape.tool != ARMarkupToolRedact) { hasMarkup = YES; break; }
    // With no marks the sent image itself is the clean comparison baseline.
    if (!hasMarkup) return YES;
    NSImage *clean = info[@"masks"] ? [self.activeCanvas renderedImageMasksOnly:YES] : self.activeCanvas.image;
    NSData *baseline = clean ? (mode ? pngForAIImage(clean,mode,NULL) : pngFor(clean)) : nil;
    if (!baseline.length) {
        self.composeValLabel.stringValue = L(@"无法生成验收底图，请重试。", @"Could not prepare the comparison image. Try again.");
        return NO;
    }
    info[@"safe_baseline_png"] = [baseline base64EncodedStringWithOptions:0];
    return YES;
}
- (void)copyAnnotatedImage:(id)sender {
    [self.activeCanvas commitInlineText];
    if (![self readyToExport]) return;
    NSImage *rendered = [self.activeCanvas renderedImage];
    if (!rendered)
        return;
    NSData *pngData = pngFor(rendered);
    if (!pngData.length)
        return;
    // Write a single NSPasteboardItem with PNG so Slack/Cursor/Chrome/Linear never double-paste
    NSPasteboardItem *pbItem = [NSPasteboardItem new];
    [pbItem setData:pngData forType:NSPasteboardTypePNG];
    NSPasteboard *pb = NSPasteboard.generalPasteboard;
    [pb clearContents];
    [pb writeObjects:@[ pbItem ]];
    arHaptic(NSHapticFeedbackPatternGeneric);
    ARActionButton *btn = self.composeCopyImgBtn;
    if (btn) {
        btn.symbolName = @"checkmark";
        btn.activeState = YES;
        [btn setNeedsDisplay:YES];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1.4 * NSEC_PER_SEC),
                       dispatch_get_main_queue(), ^{
                         btn.symbolName = @"photo.on.rectangle";
                         btn.activeState = NO;
                         [btn setNeedsDisplay:YES];
                       });
    }
    [self showFloatingHudToast:L(@"✓ 已复制带标注图片", @"✓ Annotated Image Copied")];
}
- (void)reflowComposeFooterForLinked:(BOOL)linked {
    if (!self.composeSendBtn || self.composePanelWidth <= 0)
        return;
    CGFloat W = self.composePanelWidth;
    CGFloat y = self.composeSendBtn.frame.origin.y;
    NSString *sendTitle = [self composeSendTitleForLinked:linked];
    self.composeSendBtn.title = sendTitle;
    CGFloat keycapExtra = self.composeSendBtn.keycapHint.length ? 30.0 : 0.0;
    CGFloat sw = MAX(136, ceil([sendTitle sizeWithAttributes:@{
                              NSFontAttributeName : [NSFont systemFontOfSize:12.5
                                                                      weight:NSFontWeightMedium]
                          }]
                                   .width) +
                              42 + keycapExtra);
    self.composeSendBtn.frame = NSMakeRect(W - sw - 20, y, sw, 32);
    [self.composeSendBtn setNeedsDisplay:YES];
    CGFloat x = W - sw - 20;
    if (self.composeQueueBtn) {
        CGFloat qExtra = self.composeQueueBtn.keycapHint.length ? 26.0 : 0.0;
        CGFloat qw = (arUseEnglish() ? 86 : 94) + qExtra;
        x -= (qw + 8);
        self.composeQueueBtn.frame = NSMakeRect(x, y, qw, 32);
        [self.composeQueueBtn setNeedsDisplay:YES];
    }
    if (self.composeMdBtn) {
        self.composeMdBtn.hidden = !linked;
        if (linked) {
            CGFloat mw = arUseEnglish() ? 92 : 98;
            x -= (mw + 8);
            self.composeMdBtn.frame = NSMakeRect(x, y, mw, 32);
            [self.composeMdBtn setNeedsDisplay:YES];
        }
    }
}
- (void)showComposeReceiverMenu:(NSButton *)sender {
    NSMenu *menu = [NSMenu new];
    [self rebuildRecentReceiversMenu:menu forCompose:sender.window!=self.queueWindow];
    [menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, -4) inView:sender];
}
- (void)pickComposeReceiver:(NSMenuItem *)sender {
    if (![sender.representedObject isKindOfClass:NSDictionary.class])
        return;
    if (!NSApp.modalWindow || self.sending || self.binding || getenv("AR_MANUAL_ONLY")) return;
    [self applyQuickReceiverDict:sender.representedObject];
}
- (void)refreshComposeReceiver {
    if ([self.composeActiveInfo[@"practice"] boolValue]) return;
    BOOL linked = self.target.length > 0;
    if (self.composeActiveInfo && [self.queue indexOfObjectIdenticalTo:self.composeActiveInfo]==NSNotFound &&
        ![self.composeActiveInfo[@"target"] isEqual:[self currentDestination]]) {
        if ([self.composeActiveInfo[@"target"] length] || self.composeActiveInfo[@"evidence_reviewed"]) {
            self.composeActiveInfo[@"minimal"]=@YES;
            [self.composeActiveInfo removeObjectsForKeys:@[@"approved_context",@"element",@"element_label",
                @"url",@"window",@"document",@"ocr_text",@"cursor_hex",@"raw_png"]];
        }
        self.composeSubLabel.stringValue = [self.composeActiveInfo[@"minimal"] boolValue]
            ? L(@"已切换 · 仅图片、意见、应用和位置",@"Switched · Minimal context") : self.label ?: @"";
        self.composeSubLabel.toolTip = nil;
        self.composeActiveInfo[@"target"] = self.target ?: @"";
        self.composeActiveInfo[@"receiver_label"] = self.label ?: @"";
        [self.composeActiveInfo removeObjectForKey:@"source_candidates"];
        [self.composeActiveInfo removeObjectForKey:@"source_project"];
        [self.composeActiveInfo removeObjectForKey:@"project"];
        self.composeSourceBtn.hidden = YES;
    }
    if (self.composeReceiverBtn) {
        NSString *tag =
            linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : L(@"已连接", @"Connected")]
                   : L(@"手动复制", @"Copy MD");
        self.composeReceiverBtn.title = tag;
        self.composeReceiverBtn.btnStyle = linked ? ARBtnTint : ARBtnSubtle;
        NSFont *bf = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
        CGFloat bw = MIN(220, MAX(84, ceil([tag sizeWithAttributes:@{NSFontAttributeName : bf}].width) + 34));
        NSRect f = self.composeReceiverBtn.frame;
        CGFloat rightEdge = NSMaxX(f);
        self.composeReceiverBtn.frame = NSMakeRect(rightEdge - bw, f.origin.y, bw, f.size.height);
        [self.composeReceiverBtn setNeedsDisplay:YES];
        if (self.composeSubLabel) {
            NSRect sf = self.composeSubLabel.frame;
            sf.size.width = MAX(80, self.composeReceiverBtn.frame.origin.x - sf.origin.x - 10);
            self.composeSubLabel.frame = sf;
        }
    }
    [self reflowComposeFooterForLinked:linked];
    if (self.queueWindow.isVisible)
        [self redrawQueueWindow];
}
- (void)openClientFromCompose:(id)sender {
    // Lossless stash: preserve in-progress recording OR screenshot + markup + note before switching
    if (self.composeActiveInfo && [self.composeActiveInfo[@"video_path"] length]) {
        [self showFloatingHudToast:L(@"录屏已暂存至待发队列", @"Recording Stashed to Queue")];
        if (NSApp.modalWindow)
            [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
        dispatch_async(dispatch_get_main_queue(), ^{
          [self showClient:nil];
        });
        return;
    }
    if ([self.composeActiveInfo[@"practice"] boolValue]) return;
    if (self.composeActiveInfo && self.activeCanvas) {
        [self.activeCanvas commitInlineText];
        if (![self readyToExport] || ![self reviewNoteForSecrets]) return;
        NSImage *finalImg = [self.activeCanvas renderedImage];
        NSData *pngData = finalImg ? pngFor(finalImg) : nil;
        if (pngData.length) {
            NSMutableDictionary *stashed = [self.composeActiveInfo mutableCopy];
            [self prepareEvidence:stashed];
            if (![self prepareBaseline:stashed mode:nil]) return;
            stashed[@"png"] = pngData;
            NSString *txt = [self.activeField.stringValue
                stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
            if (!txt.length) {
                self.composeValLabel.stringValue = L(@"请输入批注后暂存。", @"Enter a note before saving.");
                [self.activeField.window makeFirstResponder:self.activeField];
                return;
            }
            stashed[@"text"] = txt;
            [self.queue addObject:stashed];
            if (![self saveQueueToDisk]) {
                [self.queue removeObjectIdenticalTo:stashed];
                return;
            }
            [self updateBadgeTitle];
            [self showFloatingHudToast:L(@"已暂存至待发队列", @"Stashed to Queue")];
        }
    }
    if (NSApp.modalWindow)
        [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
    dispatch_async(dispatch_get_main_queue(), ^{
      [self showClient:nil];
    });
}
- (void)insertPresetChip:(NSButton *)btn {
    if (!self.activeField)
        return;
    NSString *chip = btn.title;
    NSString *cur = self.activeField.stringValue ?: @"";
    if (!cur.length)
        self.activeField.stringValue = [chip stringByAppendingString:@"："];
    else if ([cur hasSuffix:@" "] || [cur hasSuffix:@"："] || [cur hasSuffix:@"\n"])
        self.activeField.stringValue = [cur stringByAppendingString:chip];
    else
        self.activeField.stringValue = [NSString stringWithFormat:@"%@，%@", cur, chip];
    [self.activeField.window makeFirstResponder:self.activeField];
    NSText *editor = [self.activeField currentEditor];
    if (editor)
        editor.selectedRange = NSMakeRange(self.activeField.stringValue.length, 0);
}
- (BOOL)control:(NSControl *)control
               textView:(NSTextView *)textView
    doCommandBySelector:(SEL)commandSelector {
    if (control == self.activeField && commandSelector == @selector(insertNewline:)) {
        if (textView.hasMarkedText)
            return NO;
        NSEventModifierFlags mods =
            NSApp.currentEvent.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
        if ((mods & NSEventModifierFlagShift) && !self.activeField.usesSingleLineMode) {
            [textView insertNewlineIgnoringFieldEditor:nil];
            return YES;
        }
        [self submitComposer:nil];
        return YES;
    }
    if (control == self.verifyRejectField && commandSelector == @selector(insertNewline:)) {
        if (textView.hasMarkedText)
            return NO;
        NSString *txt = [self.verifyRejectField.stringValue
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (txt.length)
            [self rejectVerifyNow:nil];
        return YES;
    }
    return NO;
}

- (void)ensureVerifyPollTimer {
    if (self.verifyTimer)
        return;
    self.verifyTimer = [NSTimer scheduledTimerWithTimeInterval:4.0
                                                        target:self
                                                      selector:@selector(pollPendingVerification)
                                                      userInfo:nil
                                                       repeats:YES];
}

- (void)pollPendingVerification {
    if (!self.hasUnverifiedDesktopBatch || self.pendingVerifyInfo || self.busy || self.sending || self.recSession ||
        self.verifyPanel.isVisible)
        return;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"pending_verify"}];
      NSDictionary *pend =
          [reply[@"pending"] isKindOfClass:NSDictionary.class] ? reply[@"pending"] : nil;
      if (!pend)
          return;
      NSString *rid = pend[@"id"] ?: @"";
      NSArray *rect =
          [pend[@"screen_rect"] isKindOfClass:NSArray.class] ? pend[@"screen_rect"] : nil;
      if (!rid.length || (rect.count != 4 && ![pend[@"manual_only"] boolValue] && !pend[@"auto_report"]))
          return;
      dispatch_async(dispatch_get_main_queue(), ^{
        NSString *key = pend[@"comment_id"] ?: rid;
        if (self.activeReview && ![self.activeReview[@"review_id"] isEqual:rid]) return;
        if ([self.lastNotifiedVerifyId isEqualToString:key]) return;
        self.lastNotifiedVerifyId = key;
        self.verifyUnavailable = NO;
        self.hasUnverifiedDesktopBatch = NO;
        [self.verifyTimer invalidate];
        self.verifyTimer = nil;
        // Non-intrusive: never hijack screen or capture wrong app! Surface 1-click Verify pill on dock.
        self.pendingVerifyInfo = pend;
        [self layoutFloatingDock];
        [self syncFloatingDock];
        arHaptic(NSHapticFeedbackPatternGeneric);
        [self showFloatingHudToast:L(@"✓ AI 已改完 · 点悬浮条「待验收」对比",
                                     @"✓ AI Done · Click Verify on Dock")];
      });
    });
}

#include "Verification.inc"

- (void)openLocatedSourceFile:(id)sender {
    if (self.composeSourcePath.length &&
        [NSFileManager.defaultManager fileExistsAtPath:self.composeSourcePath]) {
        [NSWorkspace.sharedWorkspace
            activateFileViewerSelectingURLs:@[ [NSURL fileURLWithPath:self.composeSourcePath] ]];
    }
}

- (void)refreshSecretCoverage {
    if (!self.detectedSecretRects.count) return;
    NSMutableArray *uncovered=[NSMutableArray array];
    for (NSValue *value in self.detectedSecretRects) {
        BOOL covered=NO;
        for (ARMarkupShape *shape in self.activeCanvas.shapes) {
            if (shape.tool!=ARMarkupToolRedact) continue;
            NSPoint a=shape.startNorm,b=shape.endNorm;
            NSRect mask=NSMakeRect(MIN(a.x,b.x),MIN(a.y,b.y),fabs(a.x-b.x),fabs(a.y-b.y));
            if (NSContainsRect(mask,value.rectValue)) { covered=YES; break; }
        }
        if (!covered) [uncovered addObject:value];
    }
    self.pendingSecretRects=uncovered;
    self.secretBanner.hidden=!uncovered.count;
    if (uncovered.count)
        self.secretLabel.stringValue = arUseEnglish()
            ? [NSString stringWithFormat:@"⚠ %@", arPlural((NSInteger)uncovered.count, @"possible secret", @"possible secrets")]
            : [NSString stringWithFormat:@"⚠ 还有 %lu 处疑似密钥", (unsigned long)uncovered.count];
}
- (void)dismissSecretBanner:(id)sender {
    self.detectedSecretRects = self.pendingSecretRects = nil;
    self.secretBanner.hidden = YES;
    [self scheduleDraft];
}

- (void)autoRedactSecrets:(id)sender {
    ARMarkupCanvas *canvas = self.activeCanvas;
    if (!canvas || !self.pendingSecretRects.count)
        return;
    for (NSValue *val in self.pendingSecretRects) {
        NSRect r = val.rectValue;
        CGFloat padX = 0.012, padY = 0.014;
        CGFloat x0 = MAX(0.0, r.origin.x - padX);
        CGFloat y0 = MAX(0.0, r.origin.y - padY);
        CGFloat x1 = MIN(1.0, NSMaxX(r) + padX);
        CGFloat y1 = MIN(1.0, NSMaxY(r) + padY);
        ARMarkupShape *sh = [ARMarkupShape new];
        sh.tool = ARMarkupToolRedact;
        sh.startNorm = NSMakePoint(x0, y0);
        sh.endNorm = NSMakePoint(x1, y1);
        [canvas.shapes addObject:sh];
    }
    [canvas setNeedsDisplay:YES];
    if (canvas.onChange)
        canvas.onChange(canvas.shapes.count);
    [self refreshSecretCoverage];
    [self scheduleDraft];
}

- (void)pinEvidence:(id)sender {
    if (![self readyToExport]) return;
    [self.activeCanvas commitInlineText];
    NSImage *img = [self.activeCanvas renderedImage];
    if (!img) return;
    [self.referencePanel close];
    NSPanel *p = [[NSPanel alloc] initWithContentRect:NSMakeRect(0,0,380,240) styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskResizable backing:NSBackingStoreBuffered defer:NO];
    p.releasedWhenClosed = NO;
    p.title = L(@"参考截图", @"Reference");
    p.level = NSFloatingWindowLevel;
    p.hidesOnDeactivate = NO;
    p.worksWhenModal = YES;
    NSImageView *view = [NSImageView imageViewWithImage:img];
    view.imageScaling = NSImageScaleProportionallyUpOrDown;
    p.contentView = view;
    self.referencePanel = p;
    [p center]; [p orderFront:nil];
}
#include "Evidence.inc"

- (void)compose:(NSImage *)img info:(NSMutableDictionary *)info {
    BOOL practicing = [info[@"practice"] boolValue];
    BOOL linked = !practicing && [self currentDestination].length>0;
    info[@"target"] = practicing ? @"" : [self currentDestination];
    NSDictionary *rctx = practicing ? nil : [self currentReviewContext];
    if (practicing) {
        info[@"receiver_label"] = L(@"本地练习", @"Local practice");
    } else if (rctx) {
        info[@"review_context"] = rctx;
        info[@"receiver_label"] =
            [self.activeReview[@"agent_label"] length] ? self.activeReview[@"agent_label"]
                                                       : (self.label ?: L(@"手动复制", @"Copy"));
    } else {
        info[@"receiver_label"] = self.label ?: L(@"手动复制", @"Copy");
    }

    NSString *appName = info[@"application"] ?: @"";
    NSString *elemLabel = info[@"element_label"] ?: @"";
    NSString *urlStr = info[@"url"] ?: @"";
    NSString *winTitle = info[@"window"] ?: @"";
    NSString *docPath = info[@"document"] ?: @"";
    NSMutableArray *parts = [NSMutableArray array];
    if (appName.length)
        [parts addObject:appName];
    if (elemLabel.length)
        [parts addObject:elemLabel];
    if (urlStr.length)
        [parts addObject:urlStr];
    else if (docPath.length)
        [parts addObject:docPath.lastPathComponent];
    else if (winTitle.length)
        [parts addObject:winTitle];
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : L(@"桌面选区批注", @"Screen Region Annotation");

    NSScreen *activeScr = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    NSPoint curMouse = NSEvent.mouseLocation;
    for (NSScreen *s in NSScreen.screens) {
        if (NSPointInRect(curMouse, s.frame)) {
            activeScr = s;
            break;
        }
    }
    CGFloat maxScrW = activeScr ? MAX(724, floor(activeScr.visibleFrame.size.width - 48)) : 1200;
    CGFloat maxScrH = activeScr ? MAX(520, floor(activeScr.visibleFrame.size.height - 48)) : 800;
    CGFloat W = MIN(maxScrW, 748), H = MIN(maxScrH, 624);
    CGFloat canvasH = MAX(180, H - 322);
    ComposePanel *panel =
        [[ComposePanel alloc] initWithContentRect:NSMakeRect(0, 0, W, H)
                                        styleMask:NSWindowStyleMaskTitled |
                                                  NSWindowStyleMaskResizable |
                                                  NSWindowStyleMaskFullSizeContentView
                                          backing:NSBackingStoreBuffered
                                            defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.minSize = NSMakeSize(724, 520);
    panel.level = NSFloatingWindowLevel;
    panel.hasShadow = YES;
    panel.delegate = self;
    self.composePanel = panel;
    self.composeExpanded = NO;
    self.composeNormalFrame = NSZeroRect;

    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    panel.contentView = bg;

    // Header: branded gradient squircle + title + context + active receiver switcher pill
    ARBadgeIcon *cmpBadge =
        iconBadge(bg, @"viewfinder", arAccentBlue(), NSMakeRect(20, H - 52, 30, 30));
    cmpBadge.brandStyle = YES;
    cmpBadge.cornerRadius = 8.0;
    self.composeBadge = cmpBadge;

    NSTextField *titleLabel =
        [NSTextField labelWithString:L(@"这里怎么改？", @"What should change?")];
    titleLabel.frame = NSMakeRect(58, H - 40, 240, 20);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];
    self.composeTitleLabel = titleLabel;

    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : L(@"已连接", @"Connected")]
               : L(@"手动复制", @"Copy MD");
    NSFont *badgeFont = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat bw = MIN(220, MAX(84, ceil([agentTag sizeWithAttributes:@{NSFontAttributeName : badgeFont}].width) + 34));
    ARActionButton *recvSwitch =
        actionBtn(bg, agentTag, NSMakeRect(W - bw - 20, H - 48, bw, 24), self,
                  @selector(showComposeReceiverMenu:), linked ? ARBtnTint : ARBtnSubtle,
                  @"chevron.down");
    recvSwitch.cornerRadius = 12;
    recvSwitch.font = badgeFont;
    recvSwitch.symbolTrailing = YES;
    recvSwitch.symbolPointSize = 9.5;
    recvSwitch.toolTip = L(@"点击 1 秒切换接收 Agent 或会话", @"Click to switch receiver agent/chat");
    self.composeReceiverBtn = recvSwitch;
    self.composeActiveInfo = info;
    self.composePanelWidth = W;

    NSTextField *subLabel = [NSTextField labelWithString:contextLine];
    subLabel.frame = NSMakeRect(58, H - 56, MAX(80, recvSwitch.frame.origin.x - 68), 15);
    subLabel.font = [NSFont systemFontOfSize:11.5];
    subLabel.textColor = NSColor.secondaryLabelColor;
    subLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:subLabel];
    self.composeSubLabel = subLabel;

    // CleanShot X-style elevated markup toolbar card (right-anchored groups -> zero overlap in EN/ZH)
    CGFloat tbW = W - 40;
    ARDynamicBox *toolBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, H - 102, tbW, 38)];
    toolBar.cornerRadius = 10.5;
    toolBar.borderWidth = 1.0;
    toolBar.borderColor = arCardBorder();
    toolBar.bgColor = arCardBg();
    toolBar.elevatedShadow = YES;
    [bg addSubview:toolBar];
    self.composeToolBar = toolBar;

    NSArray<NSString *> *toolLabels =
        arUseEnglish() ? @[ @"View", @"Arrow", @"Box", @"Step", @"Pen", @"Text", @"Redact" ]
                       : @[ @"查看", @"箭头", @"框选", @"序号", @"画笔", @"文字", @"打码" ];
    NSArray<NSString *> *toolSyms = @[
        @"cursorarrow", @"arrow.up.right", @"rectangle.dashed", @"1.circle", @"pencil.tip",
        @"textformat", @"checkerboard.rectangle"
    ];
    NSMutableArray<ARActionButton *> *toolBtns = [NSMutableArray array];
    CGFloat tx = 8;
    for (NSInteger i = 0; i < 7; i++) {
        CGFloat tw = arUseEnglish() ? (i == 6 ? 64 : (i == 1 ? 58 : 49)) : 52;
        ARActionButton *tb =
            actionBtn(toolBar, toolLabels[i], NSMakeRect(tx, 5, tw, 28), self,
                      @selector(markupToolChanged:), ARBtnGhost, toolSyms[i]);
        tb.tag = i;
        tb.symbolPointSize = 10.5;
        tb.toolTip = [NSString stringWithFormat:@"%@  ⌘%ld", toolLabels[i], (long)i+1];
        tb.cornerRadius = 7;
        tb.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        tb.activeState = (i == ARMarkupToolArrow);
        [toolBtns addObject:tb];
        tx += tw + 2;
    }
    self.markupToolBtns = toolBtns;
    __weak Desk *weakSelf = self;
    panel.onSelectTool = ^(NSInteger idx) {
      [weakSelf selectMarkupToolIndex:idx];
    };
    panel.onCopyImage = ^{
      [weakSelf copyAnnotatedImage:nil];
    };
    panel.onUndoMarkup = ^BOOL {
      if (weakSelf.activeCanvas.canUndo &&
          (!weakSelf.activeField.stringValue.length ||
           weakSelf.activeField.currentEditor == nil)) {
          [weakSelf markupUndo:nil];
          return YES;
      }
      return NO;
    };
    panel.onRedoMarkup = ^BOOL {
      if (weakSelf.activeCanvas.canRedo &&
          (!weakSelf.activeField.stringValue.length ||
           weakSelf.activeField.currentEditor == nil)) {
          [weakSelf markupRedo:nil];
          return YES;
      }
      return NO;
    };
    panel.onZoomStep = ^(NSInteger delta) {
      if (delta > 0)
          [weakSelf markupZoomIn:nil];
      else if (delta < 0)
          [weakSelf markupZoomOut:nil];
      else
          [weakSelf markupZoomReset:nil];
    };

    ARDynamicBox *tSep = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(tbW - 287, 9, 1, 20)];
    tSep.bgColor = arHairlineColor();
    [toolBar addSubview:tSep];
    self.composeToolSep1 = tSep;

    NSArray<NSColor *> *palette = markupPalette();
    NSArray<NSString *> *paletteNames = @[
        L(@"红色",@"Red"), L(@"蓝色",@"Blue"), L(@"橙色",@"Orange"),
        L(@"绿色",@"Green"), L(@"紫色",@"Violet"), L(@"墨黑",@"Ink")
    ];
    NSMutableArray<NSButton *> *swatches = [NSMutableArray array];
    CGFloat sx = tbW - 280;
    for (NSUInteger i = 0; i < palette.count; i++) {
        ARSwatchButton *sb = [[ARSwatchButton alloc] initWithFrame:NSMakeRect(sx, 9.5, 19, 19)];
        sb.tag = (NSInteger)i;
        sb.swatchColor = palette[i];
        sb.accessibilityLabel = paletteNames[i];
        sb.toolTip = paletteNames[i];
        sb.selectedSwatch = (i == 0);
        sb.target = self;
        sb.action = @selector(markupColorChanged:);
        [toolBar addSubview:sb];
        [swatches addObject:sb];
        sx += 20;
    }
    self.colorSwatchBtns = swatches;

    self.composeStrokeIndex = 1;
    ARActionButton *strokeBtn = actionBtn(toolBar, @"M", NSMakeRect(tbW - 156, 7, 24, 24), self,
                                          @selector(cycleMarkupStrokeWeight:), ARBtnSubtle, nil);
    strokeBtn.cornerRadius = 6.0;
    strokeBtn.font = [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightBold];
    strokeBtn.toolTip = L(@"切换线条粗细 (S / M / L)", @"Cycle stroke weight (S / M / L)");
    self.composeStrokeBtn = strokeBtn;

    ARDynamicBox *tSep2 = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(tbW - 126, 9, 1, 20)];
    tSep2.bgColor = arHairlineColor();
    [toolBar addSubview:tSep2];
    self.composeToolSep2 = tSep2;

    ARActionButton *copyImgBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 119, 5, 26, 28), self,
                  @selector(copyAnnotatedImage:), ARBtnGhost, @"photo.on.rectangle");
    copyImgBtn.cornerRadius = 7;
    copyImgBtn.toolTip = L(@"复制带标注图片 (⌘⇧C)", @"Copy Annotated Image (⌘⇧C)");
    self.composeCopyImgBtn = copyImgBtn;

    ARActionButton *undoBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 91, 5, 26, 28), self, @selector(markupUndo:),
                  ARBtnGhost, @"arrow.uturn.backward");
    undoBtn.cornerRadius = 7;
    undoBtn.enabled = NO;
    undoBtn.toolTip = L(@"撤销上一笔 (⌘Z)", @"Undo last stroke (⌘Z)");
    self.composeUndoBtn = undoBtn;

    ARActionButton *redoBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 63, 5, 26, 28), self, @selector(markupRedo:),
                  ARBtnGhost, @"arrow.uturn.forward");
    redoBtn.cornerRadius = 7;
    redoBtn.enabled = NO;
    redoBtn.toolTip = L(@"重做 (⌘⇧Z)", @"Redo stroke (⌘⇧Z)");
    self.composeRedoBtn = redoBtn;

    ARActionButton *clearBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 35, 5, 26, 28), self, @selector(markupClear:),
                  ARBtnGhost, @"trash");
    clearBtn.cornerRadius = 7;
    clearBtn.enabled = NO;
    clearBtn.toolTip = L(@"清除全部标注", @"Clear all markup");
    self.composeClearBtn = clearBtn;

    // Studio canvas frame (ARMarkupCanvas renders its own crisp 10pt rounded stage + hairline)
    ARDynamicBox *previewFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 210, tbW, canvasH)];
    previewFrame.cornerRadius = 10;
    previewFrame.bgColor = NSColor.clearColor;
    previewFrame.wantsLayer = YES;
    previewFrame.layer.cornerRadius = 10;
    previewFrame.layer.masksToBounds = YES;
    self.composePreviewFrame = previewFrame;
    ARMarkupCanvas *canvas =
        [[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0, 0, tbW, canvasH)];
    canvas.image = img;
    canvas.tool = ARMarkupToolArrow;
    __weak ARMarkupCanvas *trackingCanvas = canvas;
    __block NSInteger previousPin = 0;
    canvas.onChange = ^(NSUInteger count) {
      ARMarkupShape *last = trackingCanvas.shapes.lastObject;
      NSInteger latestPin = [trackingCanvas nextPinNumber] - 1;
      if (last.tool == ARMarkupToolPin && latestPin > previousPin && ![info[@"practice"] boolValue]) {
          NSString *existing = weakSelf.activeField.stringValue ?: @"";
          weakSelf.activeField.stringValue = [NSString stringWithFormat:@"%@%@%ld. ",existing,existing.length ? @"\n" : @"",(long)latestPin];
      }
      previousPin = latestPin;
      [weakSelf refreshSecretCoverage];
      [weakSelf clearDraftFor:info];
      [weakSelf scheduleDraft];
      undoBtn.enabled = trackingCanvas.canUndo;
      redoBtn.enabled = trackingCanvas.canRedo;
      clearBtn.enabled = count > 0;
      [undoBtn setNeedsDisplay:YES];
      [redoBtn setNeedsDisplay:YES];
      [clearBtn setNeedsDisplay:YES];
    };
    canvas.onZoomChange = ^(CGFloat z) {
      [weakSelf syncComposeZoomHud];
    };
    [previewFrame addSubview:canvas];

    // Floating Zoom & Expand HUD pill (bottom-right inside canvas, zero overlap with toolbar or secret banner)
    CGFloat hudW = 136, hudH = 28;
    ARDynamicBox *zoomHud =
        [[ARDynamicBox alloc] initWithFrame:NSMakeRect(tbW - hudW - 10, 10, hudW, hudH)];
    zoomHud.cornerRadius = 8.5;
    zoomHud.borderWidth = 1.0;
    zoomHud.borderColor = arCardBorder();
    zoomHud.bgColor = arDynamicColor(
        [NSColor colorWithWhite:1.0 alpha:0.94],
        [NSColor colorWithRed:0.125 green:0.133 blue:0.156 alpha:0.94]);
    zoomHud.elevatedShadow = YES;
    zoomHud.blockWindowDrag = YES;

    ARActionButton *zOut = actionBtn(zoomHud, @"", NSMakeRect(4, 3, 24, 22), self,
                                     @selector(markupZoomOut:), ARBtnGhost, @"minus");
    zOut.cornerRadius = 6;
    zOut.symbolPointSize = 10.5;
    zOut.toolTip = L(@"缩小图片 (⌘- / 滚轮 / 双指捏合)", @"Zoom out (⌘- / Scroll / Pinch)");
    self.composeZoomOutBtn = zOut;

    ARActionButton *zReset = actionBtn(zoomHud, @"100%", NSMakeRect(30, 3, 44, 22), self,
                                       @selector(markupZoomReset:), ARBtnGhost, nil);
    zReset.cornerRadius = 6;
    zReset.font = [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightMedium];
    zReset.toolTip = L(@"点击重置为适应画布 (⌘0 · 放大后可双指/右键/空格拖动)",
                       @"Reset zoom to fit (⌘0 · Two-finger/Right-drag/Space-drag to pan)");
    self.composeZoomResetBtn = zReset;

    ARActionButton *zIn = actionBtn(zoomHud, @"", NSMakeRect(76, 3, 24, 22), self,
                                    @selector(markupZoomIn:), ARBtnGhost, @"plus");
    zIn.cornerRadius = 6;
    zIn.symbolPointSize = 10.5;
    zIn.toolTip = L(@"放大图片便于细致标注 (⌘+ / 滚轮 / 双指捏合)", @"Zoom in for detailed markup (⌘+ / Scroll / Pinch)");
    self.composeZoomInBtn = zIn;

    ARDynamicBox *zSep = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(104, 7, 1, 14)];
    zSep.bgColor = arHairlineColor();
    [zoomHud addSubview:zSep];

    ARActionButton *expBtn =
        actionBtn(zoomHud, @"", NSMakeRect(108, 3, 24, 22), self, @selector(toggleComposeExpand:),
                  ARBtnGhost, @"arrow.up.left.and.arrow.down.right");
    expBtn.cornerRadius = 6;
    expBtn.symbolPointSize = 10.0;
    expBtn.toolTip = L(@"展开大画布便于细致标注", @"Expand canvas for detailed markup");
    self.composeExpandBtn = expBtn;

    [previewFrame addSubview:zoomHud];
    self.composeZoomHud = zoomHud;

    // Auto-redact banner for detected API keys / tokens (dismissible via ×)
    ARDynamicBox *sBanner = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(10, 10, 298, 30)];
    sBanner.cornerRadius = 8;
    sBanner.bgColor = [NSColor colorWithRed:0.14 green:0.11 blue:0.04 alpha:0.94];
    sBanner.borderWidth = 1.0;
    sBanner.borderColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.65];
    sBanner.hidden = YES;
    NSTextField *sLbl = [NSTextField labelWithString:@""];
    sLbl.frame = NSMakeRect(10, 6, 174, 17);
    sLbl.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    sLbl.textColor = [NSColor colorWithRed:0.99 green:0.78 blue:0.32 alpha:1.0];
    [sBanner addSubview:sLbl];
    ARActionButton *redactNow =
        actionBtn(sBanner, L(@"一键打码", @"Auto-Redact"), NSMakeRect(186, 4, 84, 22), self,
                  @selector(autoRedactSecrets:), ARBtnPrimary, @"eye.slash.fill");
    redactNow.cornerRadius = 6;
    redactNow.font = [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold];
    [sBanner addSubview:redactNow];
    ARActionButton *dismissSec =
        actionBtn(sBanner, @"", NSMakeRect(273, 4, 20, 22), self, @selector(dismissSecretBanner:),
                  ARBtnGhost, @"xmark");
    dismissSec.cornerRadius = 5;
    [sBanner addSubview:dismissSec];
    [previewFrame addSubview:sBanner];
    self.secretBanner = sBanner;
    self.secretLabel = sLbl;
    self.detectedSecretRects = self.pendingSecretRects = nil;

    [bg addSubview:previewFrame];
    self.activeCanvas = canvas;
    [self syncComposeZoomHud];
    __weak ARMarkupCanvas *weakCanvas = canvas;
    panel.onCancelOverride = ^BOOL {
      if (weakCanvas && weakCanvas.inlineTextEditor) {
          [weakCanvas cancelInlineText];
          return YES;
      }
      return NO;
    };

    // Sleek custom pill preset chips (left) + Pixel-to-Source pill (right, zero canvas occlusion!)
    CGFloat cx = 20;
    NSArray<NSString *> *chips =
        arUseEnglish() ? @[ @"Spacing", @"Copy Edit", @"Contrast", @"UI Bug", @"Alignment" ]
                       : @[ @"间距对齐", @"文案修改", @"颜色对比", @"交互 Bug", @"布局错位" ];
    NSFont *chipFont = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    for (NSString *chip in chips) {
        CGFloat cw = ceil([chip sizeWithAttributes:@{NSFontAttributeName : chipFont}].width) + 20;
        if (cx + cw > W - 20)
            break;
        ARActionButton *cb = actionBtn(bg, chip, NSMakeRect(cx, 174, cw, 24), self,
                                       @selector(insertPresetChip:), ARBtnSubtle, nil);
        cb.font = chipFont;
        cb.cornerRadius = 12;
        cx += cw + 7;
    }
    self.composeChipsMaxX = cx;

    // Live Pixel-to-Source pill docked cleanly on the right of the chips row (never obscures canvas)
    CGFloat srcMaxW = MAX(140, (W - 20) - (cx + 4));
    ARActionButton *srcPill =
        actionBtn(bg, @"", NSMakeRect(W - 20 - MIN(220, srcMaxW), 174, MIN(220, srcMaxW), 24), self,
                  @selector(openLocatedSourceFile:), ARBtnTint, @"bolt.fill");
    srcPill.cornerRadius = 12;
    srcPill.font = [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightSemibold];
    srcPill.hidden = YES;
    srcPill.toolTip = L(@"已自动反查到本地源码位置，发送时将直接附带给 AI · 点击在访达定位",
                        @"Matched local source file (sent straight to AI) · Click to reveal");
    [bg addSubview:srcPill];
    self.composeSourceBtn = srcPill;
    self.composeSourcePath = nil;

    // Async <25ms Pixel-to-Source lookup over warm loopback RPC (with OCR fallback for dragged regions)
    NSDictionary *elemSnap = [info[@"element"] isKindOfClass:NSDictionary.class] ? info[@"element"] : @{};
    NSString *urlSnap = info[@"url"] ?: @"";
    NSString *docSnap = info[@"document"] ?: @"";
    NSString *ocrSnap = info[@"ocr_text"] ?: @"";
    NSString *initialTarget = info[@"target"];
    BOOL practice = [info[@"practice"] boolValue] || [info[@"minimal"] boolValue] || getenv("AR_MANUAL_ONLY");
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      if (practice) return;
      NSString *effOcr = ocrSnap;
      if (!effOcr.length && ![elemSnap[@"text"] length] && ![elemSnap[@"title"] length]) {
          NSString *detected = ocrTextForImage(img);
          if (detected.length)
              effOcr = detected;
      }
      NSDictionary *locPayload = @{
          @"client" : @"locate",
          @"target" : initialTarget ?: @"",
          @"url" : urlSnap,
          @"element" : elemSnap,
          @"ocr_text" : effOcr ?: @"",
          @"document" : docSnap,
      };
      NSDictionary *locRep = [self bridge:locPayload];
      NSArray *cands =
          [locRep[@"candidates"] isKindOfClass:NSArray.class] ? locRep[@"candidates"] : nil;
      NSString *locProj = [locRep[@"project"] isKindOfClass:NSString.class] ? locRep[@"project"] : @"";
      [NSRunLoop.mainRunLoop performInModes:@[NSModalPanelRunLoopMode, NSDefaultRunLoopMode] block:^{
        if (!weakCanvas || weakSelf.activeCanvas != weakCanvas || ![info[@"target"] isEqual:initialTarget] || [info[@"evidence_reviewed"] boolValue] || [info[@"minimal"] boolValue])
            return;
        if (effOcr.length && ![info[@"ocr_text"] length])
            info[@"ocr_text"] = effOcr;
        if (locProj.length) {
            weakSelf.composeSubLabel.stringValue = [NSString stringWithFormat:@"%@ · %@", locProj.lastPathComponent, contextLine];
            weakSelf.composeSubLabel.toolTip = locProj;
        }
        if (!cands.count || !weakSelf.composeSourceBtn)
            return;
        NSDictionary *top = cands.firstObject;
        NSString *rel = top[@"path"] ?: @"";
        NSInteger ln = [top[@"line"] integerValue];
        if (!rel.length)
            return;
        info[@"source_candidates"] = cands;
        if (locProj.length)
            info[@"source_project"] = locProj;
        weakSelf.composeSourcePath = top[@"abs_path"];
        NSString *shortPath = rel.length > 20 ? [@"…" stringByAppendingString:[rel substringFromIndex:rel.length - 19]] : rel;
        NSString *txt = [NSString stringWithFormat:L(@"候选 · %@:%ld", @"Hint · %@:%ld"), shortPath, (long)ln];
        weakSelf.composeSourceBtn.toolTip = [NSString stringWithFormat:L(@"由文本搜索找到 %@:%ld，点击在访达中查看", @"Text match at %@:%ld. Reveal in Finder."), rel, (long)ln];
        weakSelf.composeSourceBtn.title = txt;
        CGFloat curW = weakSelf.composePanelWidth > 0 ? weakSelf.composePanelWidth : W;
        CGFloat availW = MAX(136, (curW - 20) - (cx + 4));
        CGFloat pw = MIN(availW, MAX(120, ceil([txt sizeWithAttributes:@{
                                                   NSFontAttributeName : weakSelf.composeSourceBtn.font
                                               }]
                                                        .width) +
                                                   32));
        NSRect pf = weakSelf.composeSourceBtn.frame;
        weakSelf.composeSourceBtn.frame = NSMakeRect(curW - 20 - pw, pf.origin.y, pw, pf.size.height);
        weakSelf.composeSourceBtn.hidden = NO;
        [weakSelf.composeSourceBtn setNeedsDisplay:YES];
      }];
    });

    self.scanningSecrets = YES;
    sBanner.hidden = NO;
    sLbl.stringValue = L(@"正在检查敏感内容…", @"Checking for secrets…");
    redactNow.hidden = dismissSec.hidden = YES;
    // Async on-device Vision scan for leaked API keys / tokens inside the crop
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSArray<NSValue *> *found = arDetectSecretRects(img);
      [NSRunLoop.mainRunLoop performInModes:@[NSModalPanelRunLoopMode, NSDefaultRunLoopMode] block:^{
        if (!weakCanvas || weakSelf.activeCanvas != weakCanvas || !weakSelf.secretBanner)
            return;
        weakSelf.scanningSecrets = NO;
        [weakSelf scheduleDraft];
        dismissSec.hidden = NO;
        if (!found.count) {
            weakSelf.secretLabel.stringValue = found ? L(@"未检测到已知密钥", @"No known secrets found") : L(@"检查失败，请手动检查", @"Scan failed · Check manually");
            weakSelf.secretBanner.hidden = found != nil;
            return;
        }
        redactNow.hidden = NO;
        weakSelf.detectedSecretRects=found;
        [weakSelf refreshSecretCoverage];
      }];
    });

    // Elevated input card with live focus ring
    ARInputBox *fieldBox = [[ARInputBox alloc] initWithFrame:NSMakeRect(20, 76, W - 40, 88)];
    [bg addSubview:fieldBox];
    self.composeFieldBox = fieldBox;

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 8, W - 64, 72)];
    field.bordered = NO;
    field.drawsBackground = NO;
    field.focusRingType = NSFocusRingTypeNone;
    field.font = [NSFont systemFontOfSize:13.5];
    field.usesSingleLineMode = NO;
    field.lineBreakMode = NSLineBreakByWordWrapping;
    field.cell.wraps = YES;
    field.cell.scrollable = NO;
    field.stringValue = info[@"_prefill_text"] ?: info[@"text"] ?: @"";
    [info removeObjectForKey:@"_prefill_text"];
    field.placeholderString =
        L(@"写下修改要求（⇧↩ 换行 · ⌘↩ 发送 · ⌥↩ 加入队列 · ⌘⇧C 复制图 · ⌘1-7 切工具）",
          @"Describe the change (⇧↩ newline · ⌘↩ send · ⌥↩ queue · ⌘⇧C copy image · ⌘1-7 tools)");
    field.delegate = self;
    [fieldBox addSubview:field];
    self.activeField = field;

    NSTextField *valLabel = [NSTextField labelWithString:@""];
    valLabel.frame = NSMakeRect(22, 62, W - 44, 14);
    valLabel.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    valLabel.textColor = NSColor.systemRedColor;
    [bg addSubview:valLabel];
    self.composeValLabel = valLabel;

    // Elevated footer bar matching the main client window architecture
    ARDynamicBox *cmpFooter = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, 62)];
    cmpFooter.bgColor = arCardBg();
    [bg addSubview:cmpFooter];
    self.composeFooter = cmpFooter;
    self.composeFooterLine = hairline(cmpFooter, 0, 61, W);

    NSString *sendTitle = [self composeSendTitleForLinked:linked];
    ARActionButton *sendBtn =
        actionBtn(cmpFooter, sendTitle, NSMakeRect(W - 168, 15, 148, 32), self,
                  @selector(submitComposer:), ARBtnPrimary, @"paperplane.fill");
    sendBtn.cornerRadius = 8.5;
    sendBtn.keyEquivalent = @"\r";
    sendBtn.keycapHint = @"⌘↩";
    self.composeSendBtn = sendBtn;

    ARActionButton *queueBtn =
        actionBtn(cmpFooter, L(@"加入队列", @"Queue"), NSMakeRect(W - 294, 15, 118, 32), self,
                  @selector(queueComposer:), ARBtnSecondary, @"tray.and.arrow.down");
    queueBtn.cornerRadius = 8.5;
    queueBtn.keycapHint = @"⌥↩";
    self.composeQueueBtn = queueBtn;

    ARActionButton *mdBtn =
        actionBtn(cmpFooter, L(@"仅复制 MD", @"Copy MD"), NSMakeRect(W - 400, 15, 98, 32), self,
                  @selector(copyMarkdownComposer:), ARBtnSubtle, @"doc.on.doc");
    mdBtn.cornerRadius = 8.5;
    self.composeMdBtn = mdBtn;
    [self reflowComposeFooterForLinked:linked];

    ARActionButton *cancelBtn =
        actionBtn(cmpFooter, L(@"取消", @"Cancel"), NSMakeRect(20, 15, 68, 32), self,
                  @selector(cancelComposer:), ARBtnSecondary, nil);
    cancelBtn.cornerRadius = 8.5;
    ARActionButton *preview = actionBtn(cmpFooter,L(@"预览", @"Review"), NSMakeRect(96,15,78,32), self,@selector(previewEvidence:),ARBtnSubtle,@"eye");
    preview.cornerRadius = 8.5;
    preview.toolTip = L(@"检查附加信息或私密复制", @"Review context or copy privately");
    ARActionButton *pin = actionBtn(cmpFooter, L(@"置顶", @"Float"), NSMakeRect(182, 15, 72, 32), self,
                                    @selector(pinEvidence:), ARBtnSubtle, @"pin");
    pin.cornerRadius = 8.5;
    pin.toolTip = L(@"置顶参考截图便于对照查看", @"Float reference screenshot on top");
    pin.accessibilityLabel = pin.toolTip;
    if (practicing) {
        recvSwitch.hidden = queueBtn.hidden = mdBtn.hidden = preview.hidden = pin.hidden = YES;
        copyImgBtn.hidden = YES;
        [self layoutComposePanel];
        titleLabel.stringValue = L(@"2 / 3   写下修改意见", @"2 / 3   Describe the change");
        subLabel.stringValue = L(@"仅本机练习 · 可以在图上画箭头或圈出重点", @"Local practice · Add an arrow or a circle if you like.");
        panel.onCopyImage = nil;
        sendBtn.title = L(@"查看预览", @"Preview");
        sendBtn.symbolName=@"eye";
        field.placeholderString=L(@"例如，把「打开」改成「查看周报」。", @"For example, rename “Open” to “View report”.");
    }

    panel.initialFirstResponder = field;
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    while (YES) {
        NSModalResponse code = [NSApp runModalForWindow:panel];
        [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(writeDraft) object:nil];
        if (self.binding && code!=NSAlertSecondButtonReturn) {
            valLabel.stringValue=L(@"正在核对接收者，请稍后再试",@"Checking receiver. Please wait.");
            continue;
        }
        if (code == NSAlertSecondButtonReturn) {
            [self clearDraftFor:info];
            [panel orderOut:nil];
            [self clearComposeState];
            return;
        }
        NSString *text = [field.stringValue
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (!text.length || text.length > 4000) {
            valLabel.stringValue =
                !text.length ? L(@"请填写修改意见", @"Add a comment") : L(@"批注最多 4000 字", @"Limit: 4000 characters");
            NSBeep();
            [panel makeFirstResponder:field];
            continue;
        }
        [canvas commitInlineText];
        if (practicing) {
            [panel orderOut:nil];
            if (![self showPracticePreview:[canvas renderedImage] note:text]) {
                [panel makeKeyAndOrderFront:nil];
                [panel makeFirstResponder:field];
                continue;
            }
            [self clearComposeState];
            return;
        }
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:0.35];
        while (self.scanningSecrets && deadline.timeIntervalSinceNow > 0)
            [NSRunLoop.mainRunLoop runMode:NSModalPanelRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.03]];
        if (![self readyToExport] || ![self reviewNoteForSecrets]) continue;
        NSImage *finalImg = [canvas renderedImage];
        NSSize origPx = NSZeroSize;
        NSString *mode = self.tokenSavings[@"vision_mode"] ?: @"balanced";
        NSData *pngData = finalImg ? pngForAIImage(finalImg, mode, &origPx) : nil;
        if (!pngData.length) {
            valLabel.stringValue = L(@"截图编码失败，请重新框选。", @"Encoding failed. Select again.");
            continue;
        }
        [self prepareEvidence:info];
        info[@"text"] = text;
        info[@"png"] = (code==ARComposeCopyMarkdown) ? (id)[pngData base64EncodedStringWithOptions:0] : pngData;
        if (origPx.width > 0 && origPx.height > 0)
            info[@"orig_size"] = @[@((NSInteger)origPx.width), @((NSInteger)origPx.height)];
        if (![self prepareBaseline:info mode:mode]) continue;
        [panel orderOut:nil];
        [self clearComposeState];
        if (code == NSAlertThirdButtonReturn) {
            [self.queue addObject:info];
            if ([self saveQueueToDisk]) [self clearDraftFor:info];
            [self updateBadgeTitle];
            if (self.queueWindow.isVisible) [self redrawQueueWindow];
            return;
        }
        if (code == ARComposeCopyMarkdown) {
            [self dispatchItems:@[ info ] forceCopy:YES];
            return;
        }
        NSMutableArray *batch = [[self matchingQueue:NO] mutableCopy];
        [batch addObject:info];
        [self.queueWindow orderOut:nil];
        [self dispatchItems:batch forceCopy:NO];
        return;
    }
}

- (void)manageQueue:(id)sender {
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil];
    if (self.recPrepActive) [self cancelRecordingPrep:nil];
    if (self.busy || self.sending || !self.queue.count)
        return;
    if (!self.queueWindow) {
        self.queueWindow = [[ARClientWindow alloc]
            initWithContentRect:NSMakeRect(0, 0, 584, 340)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskFullSizeContentView
                        backing:NSBackingStoreBuffered
                          defer:NO];
        self.queueWindow.title = L(@"待发批注队列", @"Annotation Queue");
        self.queueWindow.titleVisibility = NSWindowTitleHidden;
        self.queueWindow.titlebarAppearsTransparent = YES;
        self.queueWindow.releasedWhenClosed = NO;
        self.queueWindow.level = NSFloatingWindowLevel;
    }
    [self redrawQueueWindow];
    [NSApp activateIgnoringOtherApps:YES];
    [self centerPanelOnActiveScreen:self.queueWindow];
    [self.queueWindow makeKeyAndOrderFront:nil];
}

- (void)redrawQueueWindow {
    if (!self.queueWindow)
        return;
    CGFloat W = 584;
    CGFloat previousOffset=0;
    for (NSView *view in self.queueWindow.contentView.subviews)
        if ([view isKindOfClass:NSScrollView.class])
            previousOffset=((NSScrollView *)view).contentView.bounds.origin.y;
    NSUInteger count = self.queue.count;
    CGFloat listAreaH = MIN(312, MAX(96, count * 74 + 6));
    CGFloat H = 84 + listAreaH + 64;
    NSRect curFrame = self.queueWindow.frame;
    if (fabs(curFrame.size.width - W) > 1 || fabs(curFrame.size.height - H) > 1) {
        [self.queueWindow setContentSize:NSMakeSize(W, H)];
    }

    ARSheet *root = [[ARSheet alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    self.queueWindow.contentView = root;

    iconBadge(root, @"tray.full.fill", arAccentBlue(), NSMakeRect(20, 34, 30, 30));
    NSTextField *qTitle = caption(
        root,
        [NSString stringWithFormat:L(@"待发队列 (%lu)", @"Queue (%lu)"), (unsigned long)count],
        NSMakeRect(58, 32, 220, 22), 16, YES);
    qTitle.font = [NSFont systemFontOfSize:16 weight:NSFontWeightBold];
    NSArray *nextBatch = [self matchingQueue:YES];
    BOOL retry = ((NSDictionary *)nextBatch.firstObject)[@"request_id"] != nil;
    caption(root, retry ? L(@"先核对上次提交，新批注单独发送", @"Retry first, new notes stay queued")
                        : L(@"仅发送当前对话的批注", @"Only notes for this conversation"),
            NSMakeRect(58, 53, 245, 15), 11.5, NO);

    BOOL linked = self.target.length > 0;
    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : L(@"已连接", @"Connected")]
               : L(@"手动复制", @"Copy MD");
    NSFont *qbf = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat bw = MIN(200, MAX(84, ceil([agentTag sizeWithAttributes:@{NSFontAttributeName : qbf}].width) + 34));
    ARActionButton *qSwitch =
        actionBtn(root, agentTag, NSMakeRect(W - bw - 20, 36, bw, 24), self,
                  @selector(showComposeReceiverMenu:), linked ? ARBtnTint : ARBtnSubtle,
                  @"chevron.down");
    qSwitch.cornerRadius = 12;
    qSwitch.enabled=!self.sending && !self.binding && !getenv("AR_MANUAL_ONLY");
    qSwitch.font = qbf;
    qSwitch.symbolTrailing = YES;
    qSwitch.symbolPointSize = 9.5;
    qSwitch.toolTip = L(@"点击 1 秒切换接收 Agent 或会话", @"Click to switch receiver agent/chat");

    NSScrollView *list = scroller(root, NSMakeRect(20, 80, W - 40, listAreaH));
    NSView *doc = list.documentView;
    CGFloat rowW = W - 40;
    NSInteger n = 0;
    NSString *curDest = [self currentDestination];
    for (NSDictionary *entry in self.queue) {
        BOOL matchesCur = [(entry[@"target"] ?: @"") isEqual:curDest];
        BOOL canQuickMove = !matchesCur && !entry[@"request_id"] && !entry[@"media_missing"] && !getenv("AR_MANUAL_ONLY");
        ARCardView *card = cardBox(doc, NSMakeRect(0, n * 74, rowW, 66));
        card.cornerRadius = 10;

        NSImage *thumb = nil;
        if (entry[@"png"]) {
            NSData *raw = [entry[@"png"] isKindOfClass:NSData.class] ? entry[@"png"] :
                [[NSData alloc] initWithBase64EncodedString:entry[@"png"] options:0];
            if (raw)
                thumb = [[NSImage alloc] initWithData:raw];
        }
        ARDynamicBox *preview=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(10,11,64,44)];
        preview.cornerRadius=7;
        preview.bgColor=arStageBg();
        preview.borderWidth=1.0;
        preview.borderColor=arCardBorder();
        preview.wantsLayer=YES;
        preview.layer.cornerRadius=7;
        preview.layer.masksToBounds=YES;
        if (!matchesCur)
            preview.alphaValue = 0.78;
        NSImageView *iv=[[NSImageView alloc] initWithFrame:NSInsetRect(preview.bounds,1,1)];
        iv.wantsLayer=YES;
        iv.layer.cornerRadius=6;
        iv.layer.masksToBounds=YES;
        BOOL picture=thumb || entry[@"stored_image"];
        iv.image=thumb ?: [NSImage imageWithSystemSymbolName:entry[@"media_missing"] ? @"exclamationmark.triangle" :
            picture ? @"photo" : @"video.fill" accessibilityDescription:nil];
        iv.imageScaling=picture ? NSImageScaleProportionallyUpOrDown : NSImageScaleProportionallyDown;
        if (entry[@"stored_image"] && !entry[@"media_missing"]) {
            __weak NSImageView *weakView=iv;
            arLoadThumbAsync(arQueueImagePath(entry,NO),150,^(NSImage *image){ weakView.image=image; });
        }
        [preview addSubview:iv];
        [card addSubview:preview];

        NSString *txt = entry[@"text"];
        if (!txt.length)
            txt = entry[@"video_path"] ? L(@"选区录屏（无附加文字）", @"Screen recording")
                                       : L(@"桌面批注", @"Desktop annotation");
        CGFloat rightControlsW = canQuickMove ? 182.0 : (matchesCur ? 84.0 : 162.0);
        caption(card, txt, NSMakeRect(84, 12, MAX(120, rowW - 84 - rightControlsW), 19), 13, YES);
        if (!matchesCur) {
            NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.745 green:0.345 blue:0.025 alpha:1.0],
                                              [NSColor colorWithRed:0.992 green:0.765 blue:0.220 alpha:1.0]);
            if (canQuickMove) {
                ARActionButton *mvBtn = actionBtn(card, L(@"移入本对话", @"Move Here"),
                                                  NSMakeRect(rowW - 170, 19, 92, 28), self,
                                                  @selector(moveQueuedItemToCurrent:), ARBtnTint,
                                                  @"arrow.right.circle");
                mvBtn.tag = n;
                mvBtn.cornerRadius = 7.5;
                mvBtn.font = [NSFont systemFontOfSize:11.0 weight:NSFontWeightSemibold];
                mvBtn.symbolPointSize = 10.5;
                mvBtn.enabled = !self.sending && !self.binding;
                mvBtn.toolTip = L(@"将这条批注移入当前对话（仅保留图片、意见与应用信息）",
                                  @"Move this item into the active conversation (minimal context)");
            } else {
                CGFloat bw2 = arMeasurePillWidth(L(@"非当前对话", @"Other chat"), 72.0);
                pillBadge(card, L(@"非当前对话", @"Other chat"), NSMakeRect(rowW - 78 - bw2, 23, bw2, 20),
                          aaAmber, [NSColor.systemOrangeColor colorWithAlphaComponent:0.13]);
            }
        }
        NSString *ctx = entry[@"element_label"] ?: entry[@"url"] ?: entry[@"application"]
                            ?: L(@"桌面选区", @"Screen region");
        NSString *receiver = [entry[@"receiver_label"] length] ? entry[@"receiver_label"] : L(@"手动复制", @"Copy MD");
        NSString *status=entry[@"request_id"] ? self.queueReceipts[entry[@"request_id"]][@"delivery"] : nil;
        NSDictionary *labels=@{@"received":L(@"已收到",@"Received"),@"local":L(@"可重新复制",@"Ready to copy"),
               @"queued":L(@"已排队",@"Queued"),@"launched":L(@"终端已启动",@"Terminal opened"),@"uncertain":L(@"请核对会话",@"Check delivery"),
               @"blocked":L(@"未发出",@"Blocked"),@"sending":L(@"正在投递",@"Sending"),
               @"reassigned":L(@"已重新分派",@"Reassigned"),@"changed":L(@"内容已变化",@"Changed")};
        NSString *state=status && labels[status] ? [labels[status] stringByAppendingString:@" · "] :
            entry[@"media_missing"] ? L(@"附件缺失 · ", @"Missing file · ") :
            entry[@"request_id"] ? L(@"待确认 · ", @"Unconfirmed · ") : @"";
        ctx = [NSString stringWithFormat:@"%@%@ · %@", state, receiver, ctx];
        caption(card, ctx, NSMakeRect(84, 35, MAX(120, rowW - 84 - rightControlsW), 16), 11.5, NO);

        ARActionButton *edit=actionBtn(card,@"",NSMakeRect(rowW-72,19,28,28),self,
            @selector(editQueuedNote:),ARBtnGhost,entry[@"request_id"] ? @"eye" : @"pencil");
        edit.tag=n;
        edit.cornerRadius=7;
        edit.symbolPointSize=12.5;
        edit.enabled=!self.sending;
        edit.toolTip=entry[@"request_id"] ? L(@"查看待确认批次",@"Review unconfirmed batch") :
            L(@"查看、编辑或移到当前会话",@"Review, edit or move to the current conversation");
        edit.accessibilityLabel=edit.toolTip;
        ARActionButton *del =
            actionBtn(card, @"", NSMakeRect(rowW - 38, 19, 28, 28), self,
                      @selector(removeQueueItem:), ARBtnGhost, @"trash");
        del.tag = n;
        del.cornerRadius = 7;
        del.symbolPointSize = 12.5;
        del.enabled = !self.sending;
        del.toolTip = entry[@"request_id"] ? L(@"移除待确认的整批批注", @"Remove unconfirmed batch") : L(@"移除此条", @"Remove item");
        del.accessibilityLabel=del.toolTip;
        n++;
    }
    doc.frame = NSMakeRect(0, 0, W - 40, MAX(listAreaH, n * 74));

    [list.contentView scrollToPoint:NSMakePoint(0,MIN(previousOffset,MAX(0,NSHeight(doc.bounds)-listAreaH)))];
    [list reflectScrolledClipView:list.contentView];
    ARDynamicBox *foot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, H - 58, W, 58)];
    foot.flippedCoords = YES;
    foot.bgColor = arCardBg();
    [root addSubview:foot];
    hairline(foot, 0, 0, W);

    ARActionButton *clrAll = actionBtn(foot, L(@"清空全部", @"Clear All"), NSMakeRect(20, 14, 96, 30), self,
              @selector(clearQueueAll:), ARBtnSecondary, @"trash");
    clrAll.cornerRadius = 8.0;
    clrAll.enabled = !self.sending;
    if (self.queueEditBefore && self.queueEdited && !self.queueEdited[@"request_id"] &&
        [self.queue indexOfObjectIdenticalTo:self.queueEdited]!=NSNotFound) {
        actionBtn(foot,L(@"撤销修改",@"Undo Edit"),NSMakeRect(124,14,112,30),self,
            @selector(undoQueueEdit:),ARBtnSecondary,@"arrow.uturn.backward").enabled=!self.sending;
    } else if (!nextBatch.count && count > 0) {
        CGFloat hintW = MAX(80.0, (W - 297.0) - 124.0 - 12.0);
        NSTextField *qHint = caption(foot, L(@"点「移入本对话」即可发送", @"Use Move Here to include"),
                                     NSMakeRect(124, 21, hintW, 16), 11.0, NO);
        qHint.textColor = NSColor.tertiaryLabelColor;
    }
    ARActionButton *previewBatch=actionBtn(foot,L(@"预览",@"Review"),NSMakeRect(W-297,14,96,30),
        self,@selector(previewQueuedEvidence:),ARBtnSecondary,@"eye");
    previewBatch.enabled=!self.sending && !self.binding && !retry && nextBatch.count && !self.queueReadOnly;
    previewBatch.toolTip=L(@"核对此次发送的所有附件和附加信息",@"Review all attachments and context for this delivery");
    ARActionButton *sendAll =
        actionBtn(foot,
                  [NSString stringWithFormat:retry ? L(@"核对回执 (%lu)", @"Check (%lu)") :
                              linked ? L(@"发送本对话 (%lu)", @"Send Here (%lu)") : L(@"复制批注 (%lu)", @"Copy (%lu)"),
                                             (unsigned long)nextBatch.count],
                  NSMakeRect(W - 190, 14, 170, 30), self, @selector(sendQueueFromSheet:),
                  ARBtnPrimary, @"paperplane.fill");
    sendAll.cornerRadius = 8.5;
    sendAll.keyEquivalent = @"\r";
    sendAll.keyEquivalentModifierMask=NSEventModifierFlagCommand;
    sendAll.enabled = !self.sending && !self.binding && nextBatch.count > 0;
}

- (BOOL)discardQueueEntries:(NSArray *)entries {
    // Commit the smaller index before deleting its referenced files. If a
    // write fails, keep exactly the same batch available for retry on disk.
    NSMutableArray *old = [self.queue mutableCopy];
    for (NSMutableDictionary *entry in entries) [self.queue removeObjectIdenticalTo:entry];
    if (![self saveQueueToDisk]) {
        self.queue = old;
        return NO;
    }
    for (NSDictionary *entry in entries) {
        if (entry==self.queueEdited) { self.queueEdited=nil; self.queueEditBefore=nil; }
        [self removeOwnedRecording:entry];
    }
    return YES;
}
- (BOOL)confirmRemovingEntries:(NSArray *)entries {
    NSAlert *a = arMakeAlert();
    a.messageText = [NSString stringWithFormat:L(@"从队列移除 %lu 条批注？", @"Remove %lu queued notes?"), (unsigned long)entries.count];
    a.informativeText = L(@"本地队列中的附件也会删除。待确认的批次须整体移除，已发出的内容无法撤回。", @"Queued attachments will be deleted. An unconfirmed batch stays together. Sent messages cannot be recalled.");
    [a addButtonWithTitle:L(@"取消", @"Cancel")];
    [a addButtonWithTitle:L(@"移除", @"Remove")];
    return [a runModal] == NSAlertSecondButtonReturn;
}
- (void)removeQueueItem:(NSButton *)btn {
    if (self.sending || btn.tag < 0 || btn.tag >= (NSInteger)self.queue.count) return;
    NSDictionary *entry = self.queue[btn.tag];
    NSMutableArray *entries = [NSMutableArray arrayWithObject:entry];
    if (entry[@"request_id"]) {
        for (NSDictionary *other in self.queue)
            if (other != entry && [entry[@"request_id"] isEqual:other[@"request_id"]])
                [entries addObject:other];
    }
    if ((entry[@"request_id"] || entry[@"owned_recording"]) && ![self confirmRemovingEntries:entries]) return;
    if (![self discardQueueEntries:entries]) return;
    [self updateBadgeTitle];
    [self syncFloatingDock];
    if (!self.queue.count) [self.queueWindow orderOut:nil];
    else [self redrawQueueWindow];
}
- (void)clearQueueAll:(id)sender {
    if (self.sending || !self.queue.count) return;
    NSArray *entries = [self.queue copy];
    if (![self confirmRemovingEntries:entries] || ![self discardQueueEntries:entries]) return;
    [self updateBadgeTitle];
    [self syncFloatingDock];
    [self.queueWindow orderOut:nil];
}

- (void)sendQueueFromSheet:(id)sender {
    [self.queueWindow orderOut:nil];
    [self sendQueue:nil];
}

- (NSDictionary *)bridge:(NSDictionary *)info {
    if (getenv("AR_MANUAL_ONLY")) {
        NSString *operation=info[@"client"];
        if ([@[@"bind",@"bind_recent",@"resend_history",@"retry_delivery",@"sessions",@"locate"] containsObject:operation ?: @""])
            return @{@"error":L(@"本次启动仅支持手动复制",@"Running in copy-only mode")};
        NSMutableDictionary *copy=[info mutableCopy];
        copy[@"manual_only"]=@YES;
        if (!operation || [operation isEqual:@"reject_verify"] || [operation isEqual:@"catalog"]) copy[@"target"]=@"";
        info=copy;
    }
    NSData *reqData = [NSJSONSerialization isValidJSONObject:info] ? [NSJSONSerialization dataWithJSONObject:info options:0 error:nil] : nil;
    NSString *op = info[@"client"] ?: @"";
    BOOL maintenance = [@[@"apply_update", @"setup_signing", @"install_extras"] containsObject:op];
    BOOL dispatching = [op isEqual:@"resend_history"] || [op isEqual:@"retry_delivery"];
    int64_t timeoutSec = [op isEqual:@"install_extras"] ? 1000 : maintenance ? 570 :
        ([op isEqual:@"prepare_recording"] || dispatching) ? 125 :
        (info[@"client"] || info[@"prewarm"] ? 15 : 120);

    if (!reqData)
        return @{@"error" : L(@"批注内容格式有误，请检查后重试", @"Invalid annotation payload. Check and try again.")};
    if (info[@"runtime_check"] || info[@"bootstrap"]) timeoutSec=35;
    if (!maintenance && !info[@"bootstrap"] && !info[@"runtime_check"]) {
        BOOL sent = NO;
        NSDictionary *reply = arLocalRPC(reqData, timeoutSec, &sent);
        if (reply)
            return reply;
        // Only a recorded request ID can safely recover a lost send response.
        if (sent && !info[@"request_id"])
            return @{@"error" : L(@"连接中断，操作可能已完成。请刷新历史记录后确认。",
                                  @"Connection dropped; the action may have completed. Refresh History to verify.")};
    }
    if (info[@"prewarm"])
        return nil;

    // Fallback: cold Python subprocess when local server is not yet running (e.g. cold boot or tests)
    NSTask *task = [NSTask new];
    task.launchPath = self.pythonPath ?: resolvePythonPath();
    BOOL bundled = [[NSBundle.mainBundle objectForInfoDictionaryKey:@"ARStandalone"] boolValue] &&
        [task.launchPath hasPrefix:[NSBundle.mainBundle.resourcePath stringByAppendingString:@"/Runtime/"]];
    task.arguments = bundled ? @[@"-I", @"-B", @"-m", @"agentreview.standalone", @"desktop"] :
                               @[@"-I", @"-B", @"-m", @"agentreview.desktop"];
    NSPipe *inPipe = [NSPipe pipe], *outPipe = [NSPipe pipe];
    task.standardInput = inPipe;
    task.standardOutput = outPipe;
    if (![task launchAndReturnError:nil])
        return @{@"error" : L(@"无法启动本地桥接进程", @"Failed to start local bridge process.")};

    __block NSData *outData = nil;
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      if (reqData)
          [inPipe.fileHandleForWriting writeData:reqData error:nil];
      [inPipe.fileHandleForWriting closeFile];
    });
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      outData = [outPipe.fileHandleForReading readDataToEndOfFile];
      [task waitUntilExit];
      dispatch_semaphore_signal(sem);
    });
    if (dispatch_semaphore_wait(
            sem, dispatch_time(DISPATCH_TIME_NOW, timeoutSec * NSEC_PER_SEC)) != 0) {
        if (task.isRunning)
            [task terminate];
        return @{@"error" : L(@"操作超时，请检查本地服务或目标 Agent 状态",
                              @"Operation timed out. Check the local service or target agent.")};
    }
    if (!outData.length)
        return nil;
    return [NSJSONSerialization JSONObjectWithData:outData options:0 error:nil];
}
@end

int main(int argc, const char **argv) {
    signal(SIGPIPE, SIG_IGN);
    @autoreleasepool {
        [NSApplication sharedApplication];
        __attribute__((objc_precise_lifetime)) Desk *desk = [Desk new];
        if (argc >= 2 && (!strcmp(argv[1], "--check") || !strcmp(argv[1], "--check-out"))) {
            NSImage *sample = [NSImage imageWithSize:NSMakeSize(90, 40)
                                             flipped:NO
                                      drawingHandler:^BOOL(NSRect r) {
                                        [NSColor.blueColor setFill];
                                        NSRectFill(r);
                                        return YES;
                                      }];
            if (!NSEqualRects(region(NSMakePoint(-20, 45), NSMakePoint(-60, 15), 100),
                              NSMakeRect(-60, 55, 40, 30)) ||
                !pngFor(sample).length)
                return 2;
            NSMutableDictionary *checks=[@{@"screen":CGPreflightScreenCaptureAccess() ? @YES : @NO,
                @"accessibility":AXIsProcessTrusted() ? @YES : @NO,@"displays":@(NSScreen.screens.count)} mutableCopy];
            if ([desk isStandalone]) {
                NSDictionary *runtime=[desk bridge:@{@"runtime_check":@YES}];
                NSString *version=[NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
                BOOL ready=[runtime[@"embedded"] boolValue] && [version isEqual:runtime[@"version"]];
                checks[@"backend"]=ready ? @YES : @NO;
            }
            NSData *report=[NSJSONSerialization dataWithJSONObject:checks options:0 error:nil];
            NSString *json=[[NSString alloc] initWithData:report encoding:NSUTF8StringEncoding];
            if (!strcmp(argv[1], "--check-out") && argc >= 3) {
                [json writeToFile:[NSString stringWithUTF8String:argv[2]]
                       atomically:YES
                         encoding:NSUTF8StringEncoding
                            error:nil];
            } else {
                fputs(json.UTF8String, stdout);
            }
            return 0;
        }
        NSString *lock = [supportDir() stringByAppendingPathComponent:@"desktop.lock"];
        int fd = open(lock.fileSystemRepresentation, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd < 0) return 3;
        int attempts=getenv("AR_RESTART") ? 160 : 0;
        while (flock(fd, LOCK_EX | LOCK_NB) != 0) {
            if (errno!=EWOULDBLOCK || attempts--<=0) return 3;
            usleep(50000);
        }
        desk.lockFd = fd;
        NSApp.delegate = desk;
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp run];
    }
    return 0;
}
