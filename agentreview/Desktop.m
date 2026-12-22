#import <AVFoundation/AVFoundation.h>
#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <CoreMedia/CoreMedia.h>
#import <QuartzCore/QuartzCore.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#import <ServiceManagement/ServiceManagement.h>
#import <Vision/Vision.h>
#import <signal.h>
#import <sys/file.h>
#import <sys/stat.h>
#import "Client.h"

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
    static NSDictionary *map;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      map = @{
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
    });
    return map[role] ?: (role.length > 2 && [role hasPrefix:@"AX"] ? [role substringFromIndex:2]
                                                                  : (role ?: @"元素"));
}

static BOOL isSensitiveRole(NSString *role) {
    return [role isEqualToString:@"AXTextField"] || [role isEqualToString:@"AXTextArea"] ||
           [role isEqualToString:@"AXSecureTextField"] || [role isEqualToString:@"AXComboBox"];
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
    req.recognitionLevel = VNRequestTextRecognitionLevelFast;
    req.usesLanguageCorrection = NO;
    req.recognitionLanguages = @[ @"zh-Hans", @"en-US" ];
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
@property(copy) BOOL (^onCancelOverride)(void);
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
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqual:@"c"]) {
        if (self.onCopyImage) {
            self.onCopyImage();
            return YES;
        }
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqual:@"z"]) {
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

@interface VerifyPanel : NSPanel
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
    if (mods == NSEventModifierFlagCommand && [key isEqual:@"w"]) {
        [self orderOut:nil];
        return YES;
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
@end
@implementation ARDockCapsuleView
- (void)drawRect:(NSRect)dirtyRect {
    NSRect b = NSInsetRect(self.bounds, 0.5, 0.5);
    CGFloat r = b.size.height * 0.5;
    NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:b xRadius:r yRadius:r];
    NSGradient *grad = [[NSGradient alloc]
        initWithStartingColor:[NSColor colorWithRed:0.118 green:0.133 blue:0.173 alpha:0.96]
                  endingColor:[NSColor colorWithRed:0.075 green:0.086 blue:0.114 alpha:0.97]];
    [grad drawInBezierPath:bp angle:-90.0];

    // Subtle inner top specular rim
    [NSGraphicsContext saveGraphicsState];
    [bp addClip];
    NSBezierPath *sheen = [NSBezierPath bezierPath];
    sheen.lineWidth = 1.0;
    [sheen moveToPoint:NSMakePoint(r * 0.85, NSMaxY(b) - 0.5)];
    [sheen lineToPoint:NSMakePoint(NSMaxX(b) - r * 0.85, NSMaxY(b) - 0.5)];
    [[NSColor colorWithWhite:1.0 alpha:0.18] setStroke];
    [sheen stroke];
    [NSGraphicsContext restoreGraphicsState];

    bp.lineWidth = 1.0;
    [(self.recordingGlow ? [NSColor colorWithRed:0.961 green:0.267 blue:0.267 alpha:0.92]
                         : [NSColor colorWithWhite:1.0 alpha:0.18]) setStroke];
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
@property BOOL isMonospace;
@property BOOL hovered;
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
- (void)drawRect:(NSRect)dirtyRect {
    NSColor *bg = self.hovered ? (self.hoverColor ?: self.fillColor) : self.fillColor;
    NSRect pillR = NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:pillR xRadius:12.5 yRadius:12.5];
    if ((bg && bg.alphaComponent > 0.001) || self.borderColor) {
        if (bg && bg.alphaComponent > 0.001) {
            [bg setFill];
            [bp fill];
        }
        NSColor *bd = self.hovered ? [NSColor colorWithWhite:1.0 alpha:0.24] : self.borderColor;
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
    if (self.symbolName.length) {
        NSImageSymbolConfiguration *cfg =
            [NSImageSymbolConfiguration configurationWithPointSize:text.length ? 11.5 : 10.5
                                                            weight:NSFontWeightSemibold];
        NSImage *raw = [[NSImage imageWithSystemSymbolName:self.symbolName
                                  accessibilityDescription:nil] imageWithSymbolConfiguration:cfg];
        if (raw) {
            iconImg = [raw copy];
            [iconImg lockFocus];
            [(self.symbolColor ?: fg) set];
            NSRectFillUsingOperation(NSMakeRect(0, 0, iconImg.size.width, iconImg.size.height),
                                     NSCompositingOperationSourceAtop);
            [iconImg unlockFocus];
        }
    }
    CGFloat padX = text.length ? 9.0 : 0.0;
    CGFloat gap = (iconImg && text.length) ? 4.5 : 0.0;
    CGFloat iconW = iconImg ? iconImg.size.width : 0.0;
    CGFloat maxTextW = MAX(0.0, self.bounds.size.width - padX * 2.0 - iconW - gap);
    CGFloat drawTextW = MIN(ceil(sz.width), maxTextW);
    CGFloat totalW = iconW + gap + drawTextW;
    CGFloat x = MAX(padX, floor((self.bounds.size.width - totalW) * 0.5));
    if (iconImg) {
        CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5);
        [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                   fromRect:NSZeroRect
                  operation:NSCompositingOperationSourceOver
                   fraction:1.0
             respectFlipped:YES
                      hints:nil];
        x += iconW + gap;
    }
    if (text.length && drawTextW > 1.0) {
        CGFloat ty = floor((self.bounds.size.height - sz.height) * 0.5) - 0.5;
        [text drawInRect:NSMakeRect(x, ty, drawTextW + 1.0, sz.height + 2.0) withAttributes:attrs];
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
                                                 : @"点击选元素 · 拖拽自由框选 · Esc 取消");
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
@property(strong) NSPanel *toastPanel;
@property(strong) NSDictionary *updateInfo;
@property(strong) NSDictionary *integrations;
@property(strong) NSDictionary *storageStats;
@property(strong) NSDictionary *tokenSavings;
@property(weak) ARActionButton *composeSourceBtn;
@property(copy) NSString *composeSourcePath;
@property(strong) NSPanel *verifyPanel;
@property(strong) ARCompareView *verifyCompareView;
@property(strong) ARActionButton *verifyDiffBtn;
@property(strong) NSTextField *verifyRejectField;
@property(strong) NSDictionary *verifyReport;
@property(strong) NSDictionary *pendingVerifyInfo;
@property(strong) NSTimer *verifyTimer;
@property(strong) NSTimer *liveSessionsTimer;
@property(copy) NSString *lastNotifiedVerifyId;
@property BOOL hasUnverifiedDesktopBatch;
@property(strong) NSMutableDictionary<NSString *, NSArray *> *sessionMemCache;
@property NSUInteger sessionPageLimit;
@property(strong) NSURLSession *rpcSession;
@property(strong) dispatch_queue_t axQueue;
@property(strong) dispatch_queue_t hoverAxQueue;
@property BOOL axFetchInFlight;
@property(copy) NSString *appVersion;
@property BOOL checkingUpdate, updatingApp, signingStable, settingUpSigning, integratingAgent,
    pruningStorage;
@property EventHotKeyRef hotKeyRefA, hotKeyRefR;
@property(strong) NSArray<NSValue *> *pendingSecretRects;
@property(weak) NSView *secretBanner;
@property(weak) NSTextField *secretLabel;
@property(strong) NSWindow *client;
@property(strong) ARSidebar *sidebar;
@property(strong) ARSheet *detail;
@property(strong) NSArray *agentRows, *sessions, *historyItems;
@property NSInteger selectedHistoryIndex;
@property(strong) NSDictionary *selectedAgent, *chosen;
@property(copy) NSString *activeAgent, *activeSession, *folder;
@property(strong) NSTextField *notice;
@property(strong) NSTextField *search;
@property(strong) ARSearchBar *searchBar;
@property(strong) NSScrollView *conversations;
@property(strong) NSButton *connect, *folderButton;
@property BOOL showingSettings, showingHistory, binding, hasFfmpeg;
@property NSUInteger loadID;
- (NSDictionary *)bridge:(NSDictionary *)payload;
@property(strong) NSMutableArray<NSMutableDictionary *> *queue;
@property(strong) NSRunningApplication *lastTargetApp;
@property(strong) DockPanel *dockPanel;
@property(strong) DockGrip *grip;
@property(strong) DockPillButton *dockPickBtn;
@property(strong) DockPillButton *dockRecBtn;
@property(strong) DockPillButton *dockSendBtn;
@property(strong) DockPillButton *dockVerifyBtn;
@property(strong) DockPillButton *dockCloseBtn;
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
@end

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

static NSString *queueStorePath(void) {
    return [supportDir() stringByAppendingPathComponent:@"queue.json"];
}

static NSArray<NSColor *> *markupPalette(void) {
    return @[
        [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0],
        [NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0],
        [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:1.0],
        [NSColor colorWithRed:0.063 green:0.725 blue:0.506 alpha:1.0],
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
        NSInteger rawW = MAX(28, (NSInteger)llround((double)pw * ratio));
        NSInteger rawH = MAX(28, (NSInteger)llround((double)ph * ratio));
        size_t nw = (size_t)(rawW >= 84 ? MAX(28, (rawW / 28) * 28) : rawW);
        size_t nh = (size_t)(rawH >= 84 ? MAX(28, (rawH / 28) * 28) : rawH);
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
    NSAlert *a = [NSAlert new];
    a.messageText = title;
    a.informativeText = message;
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
        NSURLSessionConfiguration *cfg = [NSURLSessionConfiguration ephemeralSessionConfiguration];
        cfg.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
        cfg.URLCache = nil;
        cfg.HTTPMaximumConnectionsPerHost = 4;
        cfg.timeoutIntervalForRequest = 15.0;
        cfg.timeoutIntervalForResource = 180.0;
        _rpcSession = [NSURLSession sessionWithConfiguration:cfg];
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
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"Edit"];
    [editMenu addItemWithTitle:@"撤销" action:@selector(undo:) keyEquivalent:@"z"];
    NSMenuItem *redo = [editMenu addItemWithTitle:@"重做" action:@selector(redo:) keyEquivalent:@"Z"];
    redo.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [editMenu addItem:NSMenuItem.separatorItem];
    [editMenu addItemWithTitle:@"剪切" action:@selector(cut:) keyEquivalent:@"x"];
    [editMenu addItemWithTitle:@"拷贝" action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:@"粘贴" action:@selector(paste:) keyEquivalent:@"v"];
    [editMenu addItemWithTitle:@"全选" action:@selector(selectAll:) keyEquivalent:@"a"];
    editItem.submenu = editMenu;
    NSApp.mainMenu = mainMenu;
}

- (void)saveQueueToDisk {
    NSString *path = queueStorePath();
    if (!self.queue.count) {
        [NSFileManager.defaultManager removeItemAtPath:path error:nil];
        return;
    }
    if (![NSJSONSerialization isValidJSONObject:self.queue])
        return;
    NSData *data = [NSJSONSerialization dataWithJSONObject:self.queue options:0 error:nil];
    if (data) {
        [data writeToFile:path atomically:YES];
        chmod(path.fileSystemRepresentation, 0600);
    }
}

- (void)loadQueueFromDisk {
    NSData *data = [NSData dataWithContentsOfFile:queueStorePath()];
    if (!data.length)
        return;
    id parsed = [NSJSONSerialization JSONObjectWithData:data
                                                options:NSJSONReadingMutableContainers
                                                  error:nil];
    if (![parsed isKindOfClass:NSArray.class])
        return;
    NSFileManager *fm = NSFileManager.defaultManager;
    for (id item in (NSArray *)parsed) {
        if (![item isKindOfClass:NSDictionary.class])
            continue;
        NSMutableDictionary *entry = [item mutableCopy];
        id vp = entry[@"video_path"];
        if (vp && (![vp isKindOfClass:NSString.class] ||
                   ([(NSString *)vp length] && ![fm isReadableFileAtPath:(NSString *)vp])))
            continue;
        [self.queue addObject:entry];
    }
    [self updateBadgeTitle];
    [self refreshPermissionMenu];
}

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

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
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

    self.target = NSProcessInfo.processInfo.environment[@"AR_TARGET"];
    self.label = NSProcessInfo.processInfo.environment[@"AR_LABEL"] ?: L(@"自动适配", @"Auto");
    if (self.target.length && self.label.length && ![self.target hasPrefix:@"online:"])
        arRecordRecentReceiver(self.target, self.label, @"", @"", @"");

    NSMenu *menu = [NSMenu new];
    menu.delegate = self;
    self.targetStatusItem = [menu addItemWithTitle:@"" action:nil keyEquivalent:@""];
    self.targetStatusItem.enabled = NO;
    self.openClientMenuItem =
        [menu addItemWithTitle:L(@"打开 AgentReview…", @"Open AgentReview…")
                        action:@selector(showClient:)
                 keyEquivalent:@","];
    self.openClientMenuItem.target = self;
    self.recentMenuItem =
        [menu addItemWithTitle:L(@"快速切换会话", @"Quick Switch Receiver")
                        action:nil
                 keyEquivalent:@""];
    self.recentMenuItem.submenu = [NSMenu new];
    self.updateMenuItem =
        [menu addItemWithTitle:L(@"发现新版本…", @"Update available…")
                        action:@selector(openUpdateSettings:)
                 keyEquivalent:@""];
    self.updateMenuItem.target = self;
    self.updateMenuItem.hidden = YES;
    [menu addItem:NSMenuItem.separatorItem];

    self.verifyMenuItem =
        [menu addItemWithTitle:L(@"✓ 验收对比（Before / After）…",
                                 @"✓ Visual Verify (Before / After)…")
                        action:@selector(triggerPendingVerify:)
                 keyEquivalent:@""];
    self.verifyMenuItem.target = self;
    self.verifyMenuItem.hidden = YES;

    self.capMenuItem =
        [menu addItemWithTitle:L(@"点选 / 框选批注", @"Annotate Screen")
                        action:@selector(capture:)
                 keyEquivalent:@"a"];
    self.capMenuItem.target = self;

    self.recordMenuItem =
        [menu addItemWithTitle:L(@"选区录屏给 AI", @"Record Screen Region")
                        action:@selector(toggleRecord:)
                 keyEquivalent:@"r"];
    self.recordMenuItem.target = self;

    self.queueSendItem =
        [menu addItemWithTitle:L(@"立即发送待发队列 (0)", @"Send Queue (0)")
                        action:@selector(sendQueue:)
                 keyEquivalent:@""];
    self.queueSendItem.target = self;
    self.queueSendItem.hidden = YES;

    self.queueManageItem =
        [menu addItemWithTitle:L(@"管理待发队列 (0)…", @"Manage Queue (0)…")
                        action:@selector(manageQueue:)
                 keyEquivalent:@""];
    self.queueManageItem.target = self;
    self.queueManageItem.hidden = YES;

    self.pasteMenuItem =
        [menu addItemWithTitle:L(@"从剪贴板批注", @"Annotate from Clipboard")
                        action:@selector(pasteShot:)
                 keyEquivalent:@""];
    self.pasteMenuItem.target = self;
    self.lastMdMenuItem =
        [menu addItemWithTitle:L(@"复制上一条批注 MD", @"Copy Last Batch MD")
                        action:@selector(copyLastMarkdown:)
                 keyEquivalent:@""];
    self.lastMdMenuItem.target = self;
    self.lastMdMenuItem.hidden = YES;
    [menu addItem:NSMenuItem.separatorItem];

    self.dockToggleItem =
        [menu addItemWithTitle:L(@"显示窗口悬浮条", @"Show Floating Dock")
                        action:@selector(toggleDockEnabled:)
                 keyEquivalent:@""];
    self.dockToggleItem.target = self;
    self.dockResetItem =
        [menu addItemWithTitle:L(@"恢复悬浮条自动定位", @"Reset Dock Position")
                        action:@selector(resetPlacement:)
                 keyEquivalent:@""];
    self.dockResetItem.target = self;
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

    [self setupFloatingDock];
    [NSWorkspace.sharedWorkspace.notificationCenter
        addObserver:self
           selector:@selector(workspaceAppChanged:)
               name:NSWorkspaceDidActivateApplicationNotification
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
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
          NSDictionary *reply = [self bridge:@{@"bootstrap" : @YES}];
          dispatch_async(dispatch_get_main_queue(), ^{
            if (reply[@"label"]) {
                self.target = reply[@"target"] ?: @"";
                self.label = reply[@"label"];
                if (self.target.length && self.label.length && ![self.target hasPrefix:@"online:"])
                    arRecordRecentReceiver(self.target, self.label, @"", @"", @"");
                [self updateLabel];
                if ([reply[@"first_run"] boolValue])
                    [self showClient:nil];
            } else {
                self.label = reply[@"error"] ?: @"启动失败，请检查本地服务";
                [self updateLabel];
                NSString *err = reply[@"error"] ?: @"";
                if (!reply || [err containsString:@"No module"] || [err containsString:@"桥接"]) {
                    NSAlert *a = [NSAlert new];
                    a.messageText = @"未检测到本地 AgentReview 运行环境";
                    a.informativeText =
                        @"如果你是通过 DMG 首次安装，请先在终端运行一键安装命令（自动配置本地后端与命令行），然后重新打开 AgentReview。";
                    [a addButtonWithTitle:@"复制一键安装命令"];
                    [a addButtonWithTitle:@"打开设置窗"];
                    if ([a runModal] == NSAlertFirstButtonReturn) {
                        [NSPasteboard.generalPasteboard clearContents];
                        [NSPasteboard.generalPasteboard
                            setString:@"curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh"
                              forType:NSPasteboardTypeString];
                    } else {
                        [self showClient:nil];
                    }
                } else {
                    [self showClient:nil];
                }
            }
          });
        });
    } else {
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
          [self bridge:@{@"prewarm" : @YES}];
        });
        if (getenv("AR_FIRST_RUN") || getenv("AR_SHOW_CLIENT"))
            [self performSelector:@selector(showClient:) withObject:nil afterDelay:0.2];
    }
    [self syncFloatingDock];
    [self performSelector:@selector(checkUpdateSilent) withObject:nil afterDelay:3.0];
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
    self.grip.toolTip=@"拖动悬浮条 · 菜单栏可恢复自动定位";
    [pill addSubview:self.grip];

    self.dockPickBtn = makeDockButton(
        @"批注", self, @selector(capture:),
        [NSColor colorWithRed:0.231 green:0.510 blue:0.965 alpha:0.24],
        [NSColor colorWithRed:0.231 green:0.510 blue:0.965 alpha:0.38], NSColor.whiteColor);
    self.dockPickBtn.borderColor = [NSColor colorWithRed:0.376 green:0.647 blue:0.980 alpha:0.42];
    self.dockPickBtn.symbolName = @"viewfinder";
    self.dockPickBtn.symbolColor = [NSColor colorWithRed:0.490 green:0.827 blue:0.988 alpha:1.0];

    self.dockRecBtn = makeDockButton(@"录制", self, @selector(toggleRecord:),
                                     NSColor.clearColor, [NSColor colorWithWhite:1 alpha:0.14],
                                     [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0]);
    self.dockRecBtn.symbolName = @"record.circle.fill";
    self.dockRecBtn.symbolColor = [NSColor colorWithRed:1.0 green:0.322 blue:0.353 alpha:1.0];

    self.dockSendBtn = makeDockButton(
        @"发送", self, @selector(sendQueue:),
        [NSColor colorWithRed:0.145 green:0.435 blue:0.965 alpha:1.0],
        [NSColor colorWithRed:0.114 green:0.345 blue:0.865 alpha:1.0], NSColor.whiteColor);
    self.dockSendBtn.symbolName = @"paperplane.fill";

    self.dockVerifyBtn = makeDockButton(
        @"待验收", self, @selector(triggerPendingVerify:),
        [NSColor colorWithRed:0.063 green:0.651 blue:0.325 alpha:1.0],
        [NSColor colorWithRed:0.047 green:0.545 blue:0.271 alpha:1.0], NSColor.whiteColor);
    self.dockVerifyBtn.symbolName = @"checkmark.seal.fill";
    self.dockVerifyBtn.hidden = YES;

    self.dockCloseBtn = makeDockButton(@"", self, @selector(snoozeDock:), NSColor.clearColor,
                                       [NSColor colorWithWhite:1 alpha:0.16],
                                       [NSColor colorWithWhite:0.84 alpha:1.0]);
    self.dockCloseBtn.symbolName = @"xmark";

    [pill addSubview:self.dockPickBtn];
    [pill addSubview:self.dockRecBtn];
    [pill addSubview:self.dockSendBtn];
    [pill addSubview:self.dockVerifyBtn];
    [pill addSubview:self.dockCloseBtn];
    [self layoutFloatingDock];
}

- (void)layoutFloatingDock {
    if (!self.dockPanel)
        return;
    BOOL recording = self.recSession != nil;
    NSUInteger qCount = self.queue.count;

    if ([self.dockPanel.contentView isKindOfClass:ARDockCapsuleView.class]) {
        ARDockCapsuleView *cap = (ARDockCapsuleView *)self.dockPanel.contentView;
        cap.recordingGlow = recording;
        [cap setNeedsDisplay:YES];
    }

    CGFloat x = 25;
    if (!recording) {
        self.dockPickBtn.hidden = NO;
        self.dockPickBtn.pillTitle = L(@"批注", @"Annotate");
        self.dockPickBtn.symbolName = @"viewfinder";
        self.dockPickBtn.symbolColor = [NSColor colorWithRed:0.490 green:0.827 blue:0.988 alpha:1.0];
        CGFloat pickW = arUseEnglish() ? 88 : 68;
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
        self.dockRecBtn.symbolColor = [NSColor colorWithRed:1.0 green:0.322 blue:0.353 alpha:1.0];
        self.dockRecBtn.isMonospace = NO;
        self.dockRecBtn.fillColor = NSColor.clearColor;
        self.dockRecBtn.hoverColor = [NSColor colorWithWhite:1 alpha:0.14];
        self.dockRecBtn.textColor = [NSColor colorWithRed:0.965 green:0.973 blue:0.988 alpha:1.0];
        CGFloat rW = arUseEnglish() ? 78 : 64;
        self.dockRecBtn.frame = NSMakeRect(x, 6, rW, 26);
        [self.dockRecBtn setNeedsDisplay:YES];
        x += rW + 4;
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

    if (self.pendingVerifyInfo && !recording) {
        self.dockVerifyBtn.hidden = NO;
        self.dockVerifyBtn.pillTitle = L(@"待验收", @"Verify");
        CGFloat vw = arUseEnglish() ? 72 : 76;
        self.dockVerifyBtn.frame = NSMakeRect(x, 6, vw, 26);
        self.dockVerifyBtn.toolTip = L(@"AI 已改完 · 点击重拍并打开 Before/After 滑动对比",
                                       @"AI finished · Click to capture Before/After diff");
        [self.dockVerifyBtn setNeedsDisplay:YES];
        x += vw + 4;
    } else {
        self.dockVerifyBtn.hidden = YES;
    }
    if (self.verifyMenuItem)
        self.verifyMenuItem.hidden = (self.pendingVerifyInfo == nil);

    self.dockCloseBtn.hidden = recording;
    if (!recording) {
        self.dockCloseBtn.frame = NSMakeRect(x, 6, 24, 26);
        x += 30;
    } else {
        x += 6;
    }

    NSRect frame = self.dockPanel.frame;
    if (fabs(frame.size.width - x) > 0.5 || fabs(frame.size.height - 38) > 0.5) {
        BOOL hasPos = frame.size.width > 1.0 && self.dockPanel.isVisible;
        CGFloat rightEdge = NSMaxX(frame);
        frame.size.width = x;
        frame.size.height = 38;
        if (hasPos) {
            frame.origin.x = rightEdge - x;
            NSScreen *sc = self.dockPanel.screen ?: NSScreen.mainScreen ?: NSScreen.screens.firstObject;
            if (sc) {
                NSRect vis = sc.visibleFrame;
                frame.origin.x = MAX(vis.origin.x + 12, MIN(frame.origin.x, NSMaxX(vis) - x - 12));
            }
        }
        [self.dockPanel setFrame:frame display:YES];
        self.dockPanel.contentView.frame = NSMakeRect(0, 0, x, 38);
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
    BOOL hasVerify = self.pendingVerifyInfo != nil;
    BOOL autoShow = self.dockEnabled && !self.dockDismissed && isDockAllowedApp(target);
    if (!recording && !hasQueue && !hasVerify && !self.dockToast.length && !autoShow) {
        [self.dockPanel orderOut:nil];
        return;
    }
    if (self.dockDismissed && !recording && !hasQueue && !hasVerify) {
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
                if (isFullscreen && !self.recSession && !self.queue.count && !self.pendingVerifyInfo) {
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
    NSArray<NSDictionary *> *recents = arLoadRecentReceivers();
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
    if (forCompose) {
        [sub addItem:NSMenuItem.separatorItem];
        NSMenuItem *openAll = [[NSMenuItem alloc]
            initWithTitle:L(@"打开全部会话…", @"Browse All Chats…")
                   action:@selector(openClientFromCompose:)
            keyEquivalent:@""];
        openAll.target = self;
        [sub addItem:openAll];
    }
}

- (void)applyQuickReceiverDict:(NSDictionary *)rec {
    NSString *tgt = rec[@"target"] ?: @"";
    NSString *lbl = rec[@"label"] ?: (tgt.length ? @"Agent" : L(@"手动复制", @"Copy MD"));
    NSString *agent = rec[@"agent"] ?: @"";
    NSString *session = rec[@"session"] ?: @"";
    self.target = tgt;
    self.label = lbl;
    if (agent.length)
        self.activeAgent = agent;
    else if (!tgt.length)
        self.activeAgent = @"manual";
    self.activeSession = session.length ? session : (tgt.length ? self.activeSession : @"");
    if (tgt.length && ![agent hasPrefix:@"online:"] && ![tgt hasPrefix:@"online:"])
        arRecordRecentReceiver(tgt, lbl, agent, session, rec[@"folder"]);
    for (NSMutableDictionary *entry in self.queue)
        entry[@"target"] = tgt;
    [self saveQueueToDisk];
    [self updateLabel];
    if (self.client.isVisible) {
        [self drawSidebar];
        if (!self.showingSettings && !self.showingHistory)
            [self drawSessions];
    }
    arHaptic(NSHapticFeedbackPatternAlignment);
    // Sync active agent config to backend asynchronously
    if (agent.length) {
        NSDictionary *payload = @{
            @"client" : @"bind",
            @"agent" : agent,
            @"folder" : rec[@"folder"] ?: @"",
            @"session" : session
        };
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
          [self bridge:payload];
        });
    }
}

- (void)quickSwitchReceiver:(NSMenuItem *)sender {
    if (![sender.representedObject isKindOfClass:NSDictionary.class])
        return;
    [self applyQuickReceiverDict:sender.representedObject];
    [self flashDockToast:[NSString stringWithFormat:@"→ %@", self.label ?: @""]];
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
        self.recentMenuItem.title = L(@"快速切换会话", @"Quick Switch Receiver");
        [self rebuildRecentReceiversMenu:self.recentMenuItem.submenu forCompose:NO];
    }
    if (self.lastMdMenuItem) {
        self.lastMdMenuItem.title = L(@"复制上一条批注 MD", @"Copy Last Batch MD");
        self.lastMdMenuItem.hidden = self.lastSentMarkdown.length == 0;
    }
    if (self.verifyMenuItem) {
        self.verifyMenuItem.title = L(@"✓ 验收对比（Before / After）…",
                                      @"✓ Visual Verify (Before / After)…");
        self.verifyMenuItem.hidden = (self.pendingVerifyInfo == nil);
    }
    if (self.capMenuItem)
        self.capMenuItem.title = L(@"点选 / 框选批注", @"Annotate Screen");
    if (self.pasteMenuItem)
        self.pasteMenuItem.title = L(@"从剪贴板批注", @"Annotate from Clipboard");
    self.recordMenuItem.title =
        self.recSession ? L(@"■ 停止当前录屏", @"■ Stop Recording")
                        : L(@"选区录屏给 AI", @"Record Screen Region");
    if (self.queue.count > 0) {
        self.queueSendItem.hidden = NO;
        self.queueSendItem.title = [NSString
            stringWithFormat:L(@"立即发送待发队列 (%lu 条)", @"Send Queue (%lu)"),
                             (unsigned long)self.queue.count];
        self.queueManageItem.hidden = NO;
        self.queueManageItem.title = [NSString
            stringWithFormat:L(@"管理待发队列 (%lu 条)…", @"Manage Queue (%lu)…"),
                             (unsigned long)self.queue.count];
    } else {
        self.queueSendItem.hidden = YES;
        self.queueManageItem.hidden = YES;
    }
    BOOL dockOn = self.dockEnabled && !self.dockDismissed;
    self.dockToggleItem.title =
        dockOn ? L(@"隐藏窗口悬浮条", @"Hide Floating Dock")
               : L(@"显示窗口悬浮条", @"Show Floating Dock");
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

- (void)openScreenSettings:(id)sender {
    CGRequestScreenCaptureAccess();
    openPrivacyPane(@"Privacy_ScreenCapture");
}

- (void)relaunch:(id)sender {
    if (self.sending || self.binding || self.recSession || self.queue.count) {
        alert(@"暂时无法重启", @"请先结束录制并发送待发批注。");
        return;
    }
    NSString *bundlePath = NSBundle.mainBundle.bundlePath;
    if (self.lockFd >= 0) {
        flock(self.lockFd, LOCK_UN);
        close(self.lockFd);
        self.lockFd = -1;
    }
    if ([bundlePath hasSuffix:@".app"]) {
        NSTask *t = [NSTask new];
        t.launchPath = @"/bin/sh";
        t.arguments = @[ @"-c", @"sleep 0.4; /usr/bin/open -n \"$1\"", @"_", bundlePath ];
        [t launchAndReturnError:nil];
    }
    [NSApp terminate:nil];
}

- (void)updateLabel {
    NSString *lbl = self.label.length ? self.label : @"手动复制";
    self.item.button.toolTip = [NSString stringWithFormat:@"AgentReview · %@ · ⌥⇧A", lbl];
    self.targetStatusItem.title = [NSString stringWithFormat:@"当前接收：%@", lbl];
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

- (void)cleanupQueueVideos {
    for (NSDictionary *entry in self.queue) {
        NSString *vp = entry[@"video_path"];
        if (vp.length)
            [NSFileManager.defaultManager removeItemAtPath:vp error:nil];
    }
}

- (void)quit:(id)sender {
    if (self.busy || self.sending || self.binding || self.recSession || self.queue.count) {
        NSAlert *confirm = [NSAlert new];
        confirm.messageText = @"确认退出 AgentReview？";
        confirm.informativeText =
            self.queue.count
                ? [NSString stringWithFormat:@"当前有 %lu 条未发送的批注，退出将会丢弃。",
                                             (unsigned long)self.queue.count]
                : @"当前有操作正在进行，确认强制退出？";
        [confirm addButtonWithTitle:@"取消"];
        [confirm addButtonWithTitle:@"强制退出"];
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
    [self cleanupQueueVideos];
    [NSApp terminate:nil];
}

- (void)access:(id)sender {
    AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)
                                      @{(__bridge NSString *)kAXTrustedCheckOptionPrompt : @YES});
    openPrivacyPane(@"Privacy_Accessibility");
}

- (BOOL)ensureScreenPermission {
    if (CGPreflightScreenCaptureAccess())
        return YES;
    CGRequestScreenCaptureAccess();
    NSAlert *a = [NSAlert new];
    a.messageText = @"需要开启屏幕录制权限";
    a.informativeText =
        @"点击「打开系统设置」后会直接跳转到「录屏与系统录音」，打开 AgentReview 开关后点击「已授权，立即重启」。\n\n如果更新版本后开关已显示开启但仍提示，请在列表中选中 AgentReview 点左下角「−」移除后再重新添加（macOS 会按签名哈希校验权限）。";
    [a addButtonWithTitle:@"打开系统设置"];
    [a addButtonWithTitle:@"已授权，立即重启"];
    [a addButtonWithTitle:@"稍后"].keyEquivalent = @"\e";
    NSModalResponse res = [a runModal];
    if (res == NSAlertFirstButtonReturn) {
        openPrivacyPane(@"Privacy_ScreenCapture");
    } else if (res == NSAlertSecondButtonReturn) {
        self.busy = NO;
        [self relaunch:nil];
    }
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
        [self compose:img info:[NSMutableDictionary dictionary]];
    else
        alert(@"剪贴板没有图片", @"按 ⇧⌃⌘4 框选截图，再从菜单栏选择「从剪贴板批注」。");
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
        dispatch_semaphore_t sem1 = dispatch_semaphore_create(0);
        [SCShareableContent
            getShareableContentExcludingDesktopWindows:NO
                                   onScreenWindowsOnly:YES
                                     completionHandler:^(SCShareableContent *content, NSError *err) {
                                       if (!err) {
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
                                                          excludingWindows:@[]];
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

- (void)capture:(id)sender {
    if (self.binding || self.busy || self.sending || self.recSession)
        return;
    [self beginCaptureUI];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    if (targetApp.terminated)
        targetApp = nil;
    NSMutableDictionary *info = contextForApp(targetApp);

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
                alert(@"截图失败", @"请检查屏幕录制权限，或改用剪贴板批注。");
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
    if (self.binding || self.busy || self.sending)
        return;
    [self beginCaptureUI];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    if (targetApp.terminated)
        targetApp = nil;
    NSMutableDictionary *info = contextForApp(targetApp);
    [NSApp activateIgnoringOtherApps:YES];
    if ([self ensureScreenPermission]) {
        NSRect r = [self selectRegionForApp:targetApp info:info allowHover:NO];
        if (!NSIsEmptyRect(r) && (r.size.width < 20 || r.size.height < 20)) {
            [info removeObjectForKey:@"_display_id"];
            [info removeObjectForKey:@"_crop_rect"];
            alert(@"录屏区域太小", @"请拖拽至少 20 × 20 像素的区域再开始录屏。");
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

            NSString *path = [NSTemporaryDirectory()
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
                alert(@"无法开始录屏", @"请检查屏幕录制权限后重试。");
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
        alert(@"录屏未能保存",
              error.localizedDescription ?: @"录制时间过短或未捕获到画面，请检查屏幕录制权限后重试。");
        [self syncFloatingDock];
        return;
    }

    [self beginCaptureUI];
    [NSApp activateIgnoringOtherApps:YES];

    info[@"video_path"] = path;
    info[@"duration_ms"] = @(MAX(500, durMs));
    NSImage *thumb = [self thumbnailForVideoAtPath:path];
    [self composeRecording:thumb durationMs:MAX(500, durMs) info:info];
    self.busy = NO;
    [self updateBadgeTitle];
    [self syncFloatingDock];
}

- (NSString *)composeSendTitleForLinked:(BOOL)linked {
    NSUInteger queued = self.queue.count;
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
    [self.toastPanel orderFrontRegardless];
    NSUInteger hudSeq = ++self.toastSeq;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2.1 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      if (self.toastSeq == hudSeq && !self.dockToast.length)
          [self.toastPanel orderOut:nil];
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

- (void)toggleVideoPreview:(NSButton *)btn {
    if (!self.previewPlayer)
        return;
    ARActionButton *ab = [btn isKindOfClass:ARActionButton.class] ? (ARActionButton *)btn : nil;
    if (self.previewPlayer.rate > 0.01) {
        [self.previewPlayer pause];
        btn.title = L(@"播放预览", @"Preview");
        if (ab)
            ab.symbolName = @"play.fill";
    } else {
        CMTime dur = self.previewPlayer.currentItem.duration;
        CMTime cur = self.previewPlayer.currentTime;
        if (CMTIME_IS_NUMERIC(dur) && CMTimeCompare(cur, CMTimeSubtract(dur, CMTimeMake(1, 10))) >= 0)
            [self.previewPlayer seekToTime:kCMTimeZero];
        self.previewThumbView.hidden = YES;
        [self.previewPlayer play];
        btn.title = L(@"暂停预览", @"Pause");
        if (ab)
            ab.symbolName = @"pause.fill";
    }
    [btn setNeedsDisplay:YES];
}

- (void)composeRecording:(NSImage *)thumb
              durationMs:(NSInteger)durMs
                    info:(NSMutableDictionary *)info {
    BOOL linked = self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL;
    if (self.target)
        info[@"target"] = self.target;

    NSString *appName = info[@"application"] ?: @"";
    NSString *urlStr = info[@"url"] ?: @"";
    NSString *winTitle = info[@"window"] ?: @"";
    NSMutableArray *parts = [NSMutableArray array];
    if (appName.length)
        [parts addObject:appName];
    if (urlStr.length)
        [parts addObject:urlStr];
    else if (winTitle.length)
        [parts addObject:winTitle];
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : @"屏幕选区录屏";

    CGFloat W = 508, H = 446;
    ComposePanel *panel =
        [[ComposePanel alloc] initWithContentRect:NSMakeRect(0, 0, W, H)
                                        styleMask:NSWindowStyleMaskTitled |
                                                  NSWindowStyleMaskFullSizeContentView
                                          backing:NSBackingStoreBuffered
                                            defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.level = NSFloatingWindowLevel;
    panel.hasShadow = YES;

    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    panel.contentView = bg;

    iconBadge(bg, @"video.fill", NSColor.systemRedColor, NSMakeRect(20, H - 52, 30, 30));

    NSTextField *titleLabel = [NSTextField
        labelWithString:[NSString stringWithFormat:L(@"录屏已完成 · %@", @"Recording Ready · %@"),
                                                   formatDurationSec(MAX(1, (durMs + 500) / 1000))]];
    titleLabel.frame = NSMakeRect(58, H - 40, 240, 20);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];

    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : @"T3"]
               : L(@"手动复制", @"Copy MD");
    NSFont *badgeFont = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat bw = MIN(200, MAX(84, ceil([agentTag sizeWithAttributes:@{NSFontAttributeName : badgeFont}].width) + 34));
    ARActionButton *recSwitch =
        actionBtn(bg, agentTag, NSMakeRect(W - bw - 20, H - 48, bw, 24), self,
                  @selector(showComposeReceiverMenu:), linked ? ARBtnTint : ARBtnSubtle,
                  @"chevron.down");
    recSwitch.cornerRadius = 12;
    recSwitch.font = badgeFont;
    recSwitch.symbolTrailing = YES;
    recSwitch.symbolPointSize = 9.5;
    recSwitch.toolTip = L(@"点击 1 秒切换接收 Agent 或会话", @"Click to switch receiver agent/chat");
    self.composeReceiverBtn = recSwitch;
    self.composeActiveInfo = info;
    self.composePanelWidth = W;

    NSTextField *subLabel = [NSTextField labelWithString:contextLine];
    subLabel.frame = NSMakeRect(58, H - 56, MAX(80, recSwitch.frame.origin.x - 68), 15);
    subLabel.font = [NSFont systemFontOfSize:11.5];
    subLabel.textColor = NSColor.secondaryLabelColor;
    subLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:subLabel];
    self.composeSubLabel = subLabel;

    NSView *previewFrame = [[NSView alloc] initWithFrame:NSMakeRect(20, 166, W - 40, 214)];
    previewFrame.wantsLayer = YES;
    previewFrame.layer.cornerRadius = 12;
    previewFrame.layer.borderWidth = 1.0;
    previewFrame.layer.borderColor = arCardBorder().CGColor;
    previewFrame.layer.backgroundColor = arStageBg().CGColor;
    previewFrame.layer.masksToBounds = YES;
    NSImageView *preview = nil;
    if (thumb) {
        preview = [NSImageView imageViewWithImage:thumb];
        preview.frame = NSMakeRect(8, 8, W - 56, 198);
        preview.imageScaling = NSImageScaleProportionallyUpOrDown;
        [previewFrame addSubview:preview];
    }
    self.previewThumbView = preview;
    NSString *videoPath = info[@"video_path"];
    id endObs = nil;
    if (videoPath.length && [NSFileManager.defaultManager isReadableFileAtPath:videoPath]) {
        AVPlayer *player = [AVPlayer playerWithURL:[NSURL fileURLWithPath:videoPath]];
        player.muted = YES;
        AVPlayerLayer *playerLayer = [AVPlayerLayer playerLayerWithPlayer:player];
        playerLayer.videoGravity = AVLayerVideoGravityResizeAspect;
        NSView *videoHost = [[NSView alloc] initWithFrame:previewFrame.bounds];
        videoHost.layer = playerLayer;
        videoHost.wantsLayer = YES;
        [previewFrame addSubview:videoHost positioned:NSWindowAbove relativeTo:preview];
        self.previewPlayer = player;

        ARActionButton *playBtn =
            actionBtn(bg, L(@"播放预览", @"Preview"), NSMakeRect(20, 130, 96, 26), self,
                      @selector(toggleVideoPreview:), ARBtnSecondary, @"play.fill");
        playBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        self.previewPlayBtn = playBtn;

        __weak Desk *weakSelf = self;
        endObs = [NSNotificationCenter.defaultCenter
            addObserverForName:AVPlayerItemDidPlayToEndTimeNotification
                        object:player.currentItem
                         queue:NSOperationQueue.mainQueue
                    usingBlock:^(NSNotification *note) {
                      [weakSelf.previewPlayer seekToTime:kCMTimeZero];
                      weakSelf.previewPlayBtn.title = L(@"播放预览", @"Preview");
                      if ([weakSelf.previewPlayBtn isKindOfClass:ARActionButton.class])
                          ((ARActionButton *)weakSelf.previewPlayBtn).symbolName = @"play.fill";
                      [weakSelf.previewPlayBtn setNeedsDisplay:YES];
                    }];
    }
    [bg addSubview:previewFrame];

    ARDynamicBox *fieldBox = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    fieldBox.cornerRadius = 10;
    fieldBox.borderWidth = 1.0;
    fieldBox.borderColor = arCardBorder();
    fieldBox.bgColor = arCardBg();
    [bg addSubview:fieldBox];

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 12, W - 64, 22)];
    field.bordered = NO;
    field.drawsBackground = NO;
    field.focusRingType = NSFocusRingTypeNone;
    field.font = [NSFont systemFontOfSize:13.5];
    field.placeholderString =
        L(@"补充一句修改说明（可选），回车直接发给 AI…",
          @"Add a short note (optional), press Return to send…");
    field.delegate = self;
    [fieldBox addSubview:field];
    self.activeField = field;

    ARDynamicBox *recFooter = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, 60)];
    recFooter.bgColor = arCardBg();
    [bg addSubview:recFooter];
    hairline(recFooter, 0, 59, W);

    NSString *sendTitle = [self composeSendTitleForLinked:linked];
    ARActionButton *sendBtn =
        actionBtn(recFooter, sendTitle, NSMakeRect(W - 144, 14, 124, 32), self,
                  @selector(submitComposer:), ARBtnPrimary, @"paperplane.fill");
    sendBtn.cornerRadius = 8.5;
    sendBtn.keyEquivalent = @"\r";
    self.composeSendBtn = sendBtn;

    ARActionButton *queueBtn =
        actionBtn(recFooter, L(@"加入队列", @"Queue"), NSMakeRect(W - 246, 14, 94, 32),
                  self, @selector(queueComposer:), ARBtnSecondary, @"tray.and.arrow.down");
    queueBtn.cornerRadius = 8.5;
    self.composeQueueBtn = queueBtn;
    self.composeMdBtn = nil;
    [self reflowComposeFooterForLinked:linked];

    ARActionButton *cancelBtn =
        actionBtn(recFooter, L(@"丢弃", @"Discard"), NSMakeRect(20, 14, 72, 32), self,
                  @selector(cancelComposer:), ARBtnSubtle, nil);
    cancelBtn.cornerRadius = 8.5;
    cancelBtn.keyEquivalent = @"\e";

    panel.initialFirstResponder = field;
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    NSModalResponse code = [NSApp runModalForWindow:panel];
    if (endObs)
        [NSNotificationCenter.defaultCenter removeObserver:endObs];
    [self.previewPlayer pause];
    self.previewPlayer = nil;
    self.previewPlayBtn = nil;
    self.previewThumbView = nil;
    [panel orderOut:nil];
    if (code == NSAlertSecondButtonReturn) {
        [NSFileManager.defaultManager removeItemAtPath:info[@"video_path"] error:nil];
        return;
    }
    info[@"text"] = [field.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (code == NSAlertThirdButtonReturn) {
        [self.queue addObject:info];
        [self saveQueueToDisk];
        [self updateBadgeTitle];
        if (self.queueWindow.isVisible)
            [self redrawQueueWindow];
        return;
    }
    NSMutableArray *batch = [self.queue mutableCopy];
    [batch addObject:info];
    [self.queue removeAllObjects];
    [self saveQueueToDisk];
    [self.queueWindow orderOut:nil];
    [self dispatchItems:batch];
}

static BOOL isCanvasSlideApp(NSString *bundleId) {
    if (!bundleId.length)
        return NO;
    for (NSString *prefix in @[
             @"com.microsoft.Powerpoint", @"com.apple.iWork.Keynote", @"com.kingsoft.wpsoffice",
             @"com.apple.Preview", @"com.figma.", @"com.bohemiancoding.sketch",
             @"com.adobe.Acrobat", @"com.adobe.Reader", @"com.readdle.PDFExpert",
             @"com.apple.freeform"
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

    VNRecognizeTextRequest *textReq = [[VNRecognizeTextRequest alloc] init];
    textReq.recognitionLevel = VNRequestTextRecognitionLevelFast;
    textReq.recognitionLanguages = @[ @"zh-Hans", @"en-US" ];
    textReq.usesLanguageCorrection = NO;

    VNDetectRectanglesRequest *rectReq = [[VNDetectRectanglesRequest alloc] init];
    rectReq.maximumObservations = 18;
    rectReq.minimumConfidence = 0.55f;
    rectReq.minimumSize = 0.04f;
    rectReq.minimumAspectRatio = 0.12f;

    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:roiCG options:@{}];
    if (includeRects) {
        [handler performRequests:@[ textReq, rectReq ] error:nil];
    } else {
        [handler performRequests:@[ textReq ] error:nil];
    }
    CGImageRelease(roiCG);

    NSMutableArray<NSDictionary *> *out = [NSMutableArray array];
    NSMutableArray<NSDictionary *> *textLines = [NSMutableArray array];
    CGFloat roiArea = roiQ.size.width * roiQ.size.height;

    for (VNRecognizedTextObservation *obs in textReq.results) {
        VNRecognizedText *top = [obs topCandidates:1].firstObject;
        NSString *str = [top.string
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (!str.length)
            continue;
        CGRect bb = obs.boundingBox;
        CGFloat qx = roiQ.origin.x + bb.origin.x * roiQ.size.width - 4.0;
        CGFloat qy = roiQ.origin.y + (1.0 - CGRectGetMaxY(bb)) * roiQ.size.height - 3.0;
        CGFloat qw = bb.size.width * roiQ.size.width + 8.0;
        CGFloat qh = bb.size.height * roiQ.size.height + 6.0;
        if (qw < 12 || qh < 10)
            continue;
        NSRect qr = NSMakeRect(qx, qy, qw, qh);
        NSString *shortTxt = str.length > 22 ? [[str substringToIndex:22] stringByAppendingString:@"…"] : str;
        NSDictionary *entry = @{
            @"rect" : [NSValue valueWithRect:qr],
            @"label" : [NSString stringWithFormat:@"幻灯片文本 · %@", shortTxt],
            @"meta" : @{@"role" : @"SlideText", @"text" : str},
            @"text" : str,
            @"is_visual" : @YES,
        };
        [textLines addObject:entry];
        [out addObject:entry];
    }

    // Group vertically adjacent text lines into paragraph / bullet blocks for easy slide selection
    [textLines sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
      NSRect ra = [a[@"rect"] rectValue], rb = [b[@"rect"] rectValue];
      if (fabs(ra.origin.y - rb.origin.y) > 8.0)
          return ra.origin.y < rb.origin.y ? NSOrderedAscending : NSOrderedDescending;
      return ra.origin.x < rb.origin.x ? NSOrderedAscending : NSOrderedDescending;
    }];
    NSMutableArray<NSMutableDictionary *> *blocks = [NSMutableArray array];
    for (NSDictionary *ln in textLines) {
        NSRect r = [ln[@"rect"] rectValue];
        NSMutableDictionary *merged = nil;
        for (NSMutableDictionary *blk in blocks) {
            NSRect br = [blk[@"rect"] rectValue];
            CGFloat vGap = r.origin.y - NSMaxY(br);
            CGFloat maxGap = MAX(18.0, r.size.height * 1.15);
            BOOL hOverlap = (MIN(NSMaxX(br), NSMaxX(r)) - MAX(NSMinX(br), NSMinX(r))) > -24.0;
            BOOL leftAligned = fabs(NSMinX(br) - NSMinX(r)) < 36.0;
            if (vGap >= -r.size.height * 0.6 && vGap <= maxGap && (hOverlap || leftAligned)) {
                merged = blk;
                break;
            }
        }
        if (merged) {
            NSRect u = NSUnionRect([merged[@"rect"] rectValue], r);
            merged[@"rect"] = [NSValue valueWithRect:u];
            merged[@"count"] = @([merged[@"count"] integerValue] + 1);
            [(NSMutableArray *)merged[@"lines"] addObject:ln[@"text"]];
        } else {
            [blocks addObject:[@{
                @"rect" : [NSValue valueWithRect:r],
                @"count" : @1,
                @"lines" : [NSMutableArray arrayWithObject:ln[@"text"]],
            } mutableCopy]];
        }
    }
    for (NSMutableDictionary *blk in blocks) {
        if ([blk[@"count"] integerValue] < 2)
            continue;
        NSRect br = NSInsetRect([blk[@"rect"] rectValue], -4.0, -3.0);
        if (br.size.width * br.size.height > roiArea * 0.72)
            continue;
        NSString *joined = [(NSArray *)blk[@"lines"] componentsJoinedByString:@"\n"];
        NSString *first = [(NSArray *)blk[@"lines"] firstObject] ?: @"";
        NSString *shortTxt = first.length > 20 ? [[first substringToIndex:20] stringByAppendingString:@"…"] : first;
        [out addObject:@{
            @"rect" : [NSValue valueWithRect:br],
            @"label" : [NSString stringWithFormat:@"文本框 · %@", shortTxt],
            @"meta" : @{@"role" : @"SlideTextBlock", @"text" : joined},
            @"text" : joined,
            @"is_visual" : @YES,
        }];
    }

    // Add detected cards, charts, tables, images & slide shapes (slide/canvas apps only)
    for (VNRectangleObservation *rob in (includeRects ? rectReq.results : @[])) {
        CGRect bb = rob.boundingBox;
        CGFloat qx = roiQ.origin.x + bb.origin.x * roiQ.size.width;
        CGFloat qy = roiQ.origin.y + (1.0 - CGRectGetMaxY(bb)) * roiQ.size.height;
        CGFloat qw = bb.size.width * roiQ.size.width;
        CGFloat qh = bb.size.height * roiQ.size.height;
        CGFloat area = qw * qh;
        if (qw < 28 || qh < 22 || area > roiArea * 0.76)
            continue;
        [out addObject:@{
            @"rect" : [NSValue valueWithRect:NSMakeRect(qx, qy, qw, qh)],
            @"label" : L(@"幻灯片图形 / 区块", @"Slide Shape / Card"),
            @"meta" : @{@"role" : @"SlideShape"},
            @"is_visual" : @YES,
        }];
    }
    return out;
}

static NSArray<NSDictionary *> *visualElementChainAt(NSArray<NSDictionary *> *visElems, NSPoint qPt) {
    if (!visElems.count)
        return nil;
    NSMutableArray<NSDictionary *> *hits = [NSMutableArray array];
    for (NSDictionary *el in visElems) {
        NSRect r = [el[@"rect"] rectValue];
        if (NSPointInRect(qPt, NSInsetRect(r, -4.0, -4.0)))
            [hits addObject:el];
    }
    if (!hits.count)
        return nil;
    [hits sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
      NSRect ra = [a[@"rect"] rectValue], rb = [b[@"rect"] rectValue];
      CGFloat aa = ra.size.width * ra.size.height, ab = rb.size.width * rb.size.height;
      return aa < ab ? NSOrderedAscending : (aa > ab ? NSOrderedDescending : NSOrderedSame);
    }];
    // Deduplicate nearly identical boxes
    NSMutableArray<NSDictionary *> *dedup = [NSMutableArray array];
    for (NSDictionary *h in hits) {
        NSRect r = [h[@"rect"] rectValue];
        BOOL dup = NO;
        for (NSDictionary *prev in dedup) {
            NSRect pr = [prev[@"rect"] rectValue];
            if (fabs(pr.origin.x - r.origin.x) < 6 && fabs(pr.origin.y - r.origin.y) < 6 &&
                fabs(pr.size.width - r.size.width) < 10 && fabs(pr.size.height - r.size.height) < 10) {
                dup = YES;
                break;
            }
        }
        if (!dup && dedup.count < 5)
            [dedup addObject:h];
    }
    return dedup.count ? dedup : nil;
}

static NSArray<NSDictionary *> *mergeAXWithVisualChain(NSArray<NSDictionary *> *axChain,
                                                       NSArray<NSDictionary *> *visChain,
                                                       NSRect winQuartz,
                                                       BOOL preferVisual) {
    if (!visChain.count)
        return axChain;
    if (!axChain.count)
        return visChain;
    NSDictionary *firstAX = axChain.firstObject;
    NSRect axR = [firstAX[@"rect"] rectValue];
    CGFloat winArea = NSIsEmptyRect(winQuartz) ? 0 : (winQuartz.size.width * winQuartz.size.height);
    CGFloat axArea = axR.size.width * axR.size.height;
    NSString *axRole = firstAX[@"meta"][@"role"] ?: @"";
    BOOL axHasText = [firstAX[@"meta"][@"text"] length] > 0 || [firstAX[@"meta"][@"title"] length] > 0;
    BOOL axIsCoarseCanvas =
        (winArea > 0 && axArea > winArea * 0.36) ||
        ([axRole isEqual:@"AXLayoutArea"] || [axRole isEqual:@"AXImage"] ||
         ([axRole isEqual:@"AXGroup"] && !axHasText && axArea > 26000));
    if (preferVisual || axIsCoarseCanvas) {
        NSMutableArray<NSDictionary *> *merged = [visChain mutableCopy];
        for (NSDictionary *a in axChain) {
            if (merged.count < 6)
                [merged addObject:a];
        }
        return merged;
    }
    return axChain;
}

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
            ? @"悬停点选元素 · Tab/滚轮 扩父级 · Space 选整窗 · C 复制色值 · Esc 取消"
            : (allowHover
                   ? @"拖拽框选区域 · C 复制色值 · Esc 取消"
                   : @"拖拽框选要录屏的区域（至少 20×20） · Space 选整窗 · Esc 取消");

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
              arBuildVisualElements(scanCG, scanScreenFrame, primaryTop, winQuartz,
                                    preferVisualSlide);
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
        NSArray<NSDictionary *> *visFound = visualElementChainAt(visSnap, qPt);
        NSArray<NSDictionary *> *merged =
            mergeAXWithVisualChain(axFound, visFound, winQuartz, preferVisualSlide);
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
                        sh.hudToast = [NSString stringWithFormat:@"已复制色值 %@", sh.cursorHex];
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
                NSArray<NSDictionary *> *visClick = visualElementChainAt(visualElements, clickQ);
                hoverChain = mergeAXWithVisualChain(axClick, visClick, winQuartz, preferVisualSlide);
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
    if (self.binding || self.sending || !self.queue.count)
        return;
    NSMutableArray *batch = [self.queue mutableCopy];
    [self.queue removeAllObjects];
    [self saveQueueToDisk];
    [self.queueWindow orderOut:nil];
    [self updateBadgeTitle];
    [self syncFloatingDock];
    [self dispatchItems:batch];
}

- (void)dispatchItems:(NSArray<NSMutableDictionary *> *)items {
    [self dispatchItems:items forceCopy:NO];
}

- (void)dispatchItems:(NSArray<NSMutableDictionary *> *)items forceCopy:(BOOL)forceCopy {
    if (!items.count)
        return;
    BOOL linked = !forceCopy && (self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL);
    NSMutableDictionary *payload = [NSMutableDictionary dictionary];
    if (forceCopy) {
        payload[@"target"] = @"";
    } else if (self.target) {
        payload[@"target"] = self.target;
    }
    if (items.count == 1 && !items[0][@"video_path"]) {
        [payload addEntriesFromDictionary:items[0]];
        if (forceCopy)
            payload[@"target"] = @"";
    } else {
        if (forceCopy) {
            NSMutableArray *cleanItems = [NSMutableArray array];
            for (NSMutableDictionary *it in items) {
                NSMutableDictionary *c = [it mutableCopy];
                c[@"target"] = @"";
                [cleanItems addObject:c];
            }
            payload[@"items"] = cleanItems;
        } else {
            payload[@"items"] = items;
        }
    }

    self.sending = YES;
    [self updateBadgeTitle];
    [self syncFloatingDock];
    NSString *vMode = self.tokenSavings[@"vision_mode"] ?: @"balanced";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      // Encode deferred images via hardware ImageIO + 28px pre-scale off the Main Thread (<1 ms UI dismiss!)
      NSArray *targets = payload[@"items"] ?: @[ payload ];
      for (NSMutableDictionary *entry in targets) {
          if (![entry isKindOfClass:NSMutableDictionary.class])
              continue;
          NSImage *pendingImg = entry[@"_pending_image"];
          if (pendingImg) {
              [entry removeObjectForKey:@"_pending_image"];
              NSSize origPx = NSZeroSize;
              NSData *pngData = pngForAIImage(pendingImg, vMode, &origPx);
              if (pngData.length) {
                  entry[@"png"] = [pngData base64EncodedStringWithOptions:0];
                  if (origPx.width > 0 && origPx.height > 0)
                      entry[@"orig_size"] = @[ @((NSInteger)origPx.width), @((NSInteger)origPx.height) ];
              }
              if (items.count == 1 && entry == payload) {
                  [items[0] removeObjectForKey:@"_pending_image"];
                  if (entry[@"png"])
                      items[0][@"png"] = entry[@"png"];
                  if (entry[@"orig_size"])
                      items[0][@"orig_size"] = entry[@"orig_size"];
              }
          }
          NSImage *pendingRaw = entry[@"_pending_raw_image"];
          if (pendingRaw) {
              [entry removeObjectForKey:@"_pending_raw_image"];
              NSData *rawPng = pngForAIImage(pendingRaw, vMode, NULL);
              if (rawPng.length)
                  entry[@"raw_png"] = [rawPng base64EncodedStringWithOptions:0];
              if (items.count == 1 && entry == payload) {
                  [items[0] removeObjectForKey:@"_pending_raw_image"];
                  if (entry[@"raw_png"])
                      items[0][@"raw_png"] = entry[@"raw_png"];
              }
          }
          if (entry[@"ocr_text"] || entry[@"video_path"] || !entry[@"png"])
              continue;
          NSDictionary *el = entry[@"element"];
          if (el[@"text"] || el[@"title"])
              continue;
          NSData *raw = [[NSData alloc] initWithBase64EncodedString:entry[@"png"] options:0];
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
        if (reply[@"message"] && ![reply[@"delivery"] isEqual:@"sent"] &&
            ![reply[@"delivery"] isEqual:@"launched"]) {
            NSString *clip = reply[@"markdown"] ?: reply[@"message"];
            [NSPasteboard.generalPasteboard clearContents];
            [NSPasteboard.generalPasteboard setString:clip forType:NSPasteboardTypeString];
            NSString *reason = reply[@"delivery_error"];
            if (linked) {
                NSString *detail =
                    reason.length
                        ? [NSString stringWithFormat:L(@"原因：%@\n\n已将结构化 Markdown 复制到剪贴板，可直接粘贴给 AI。",
                                                       @"Reason: %@\n\nStructured Markdown copied to clipboard."),
                                                     reason]
                        : L(@"请检查接收端，未收到时可直接粘贴已复制的结构化 Markdown。",
                            @"Check the target agent, or paste the copied structured Markdown.");
                alert(L(@"自动发送未确认，已复制 Markdown", @"Delivery Unconfirmed — Copied Markdown"),
                      detail);
            } else {
                [self flashDockToast:L(@"✓ 已复制 MD", @"✓ Copied MD")];
            }
        } else if (!reply[@"message"]) {
            [self.queue
                insertObjects:items
                    atIndexes:[NSIndexSet indexSetWithIndexesInRange:NSMakeRange(0, items.count)]];
            [self saveQueueToDisk];
            [self updateBadgeTitle];
            alert(L(@"未能提交，已放回队列", @"Failed to Send — Kept in Queue"),
                  reply[@"error"] ?: L(@"请检查本地服务。", @"Check local service."));
        } else {
            NSString *sentToast =
                self.label.length ? [NSString stringWithFormat:L(@"✓ 已送达 %@", @"✓ Sent to %@"),
                                                               self.label]
                                  : L(@"✓ 已发送", @"✓ Sent");
            NSInteger tokSaved = [reply[@"tokens_saved"] integerValue];
            if (tokSaved >= 200) {
                NSString *tokStr = tokSaved >= 1000
                                       ? [NSString stringWithFormat:@"%.1fK", tokSaved / 1000.0]
                                       : [NSString stringWithFormat:@"%ld", (long)tokSaved];
                sentToast = [NSString stringWithFormat:@"%@ · 省 %@ tok", sentToast, tokStr];
            }
            self.hasUnverifiedDesktopBatch = YES;
            [self ensureVerifyPollTimer];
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
- (void)markupClear:(id)sender {
    [self.activeCanvas clearAll];
}
- (void)copyAnnotatedImage:(id)sender {
    [self.activeCanvas commitInlineText];
    NSImage *rendered = [self.activeCanvas renderedImage] ?: self.activeCanvas.image;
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
    CGFloat sw = MAX(124, ceil([sendTitle sizeWithAttributes:@{
                              NSFontAttributeName : [NSFont systemFontOfSize:12.5
                                                                      weight:NSFontWeightMedium]
                          }]
                                   .width) +
                              42);
    self.composeSendBtn.frame = NSMakeRect(W - sw - 20, y, sw, 32);
    [self.composeSendBtn setNeedsDisplay:YES];
    CGFloat x = W - sw - 20;
    if (self.composeQueueBtn) {
        CGFloat qw = arUseEnglish() ? 86 : 94;
        x -= (qw + 8);
        self.composeQueueBtn.frame = NSMakeRect(x, y, qw, 32);
        [self.composeQueueBtn setNeedsDisplay:YES];
    }
    if (self.composeMdBtn) {
        self.composeMdBtn.hidden = !linked;
        if (linked) {
            CGFloat mw = arUseEnglish() ? 94 : 102;
            x -= (mw + 8);
            self.composeMdBtn.frame = NSMakeRect(x, y, mw, 32);
            [self.composeMdBtn setNeedsDisplay:YES];
        }
    }
}
- (void)showComposeReceiverMenu:(NSButton *)sender {
    NSMenu *menu = [NSMenu new];
    [self rebuildRecentReceiversMenu:menu forCompose:YES];
    [menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, -4) inView:sender];
}
- (void)pickComposeReceiver:(NSMenuItem *)sender {
    if (![sender.representedObject isKindOfClass:NSDictionary.class])
        return;
    [self applyQuickReceiverDict:sender.representedObject];
    BOOL linked = self.target.length > 0;
    if (self.composeActiveInfo)
        self.composeActiveInfo[@"target"] = self.target ?: @"";
    if (self.composeReceiverBtn) {
        NSString *tag =
            linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : @"T3"]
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
    if (self.composeActiveInfo && self.activeCanvas) {
        [self.activeCanvas commitInlineText];
        NSImage *finalImg = [self.activeCanvas renderedImage] ?: self.activeCanvas.image;
        NSData *pngData = finalImg ? pngFor(finalImg) : nil;
        if (pngData.length) {
            NSMutableDictionary *stashed = [self.composeActiveInfo mutableCopy];
            stashed[@"png"] = [pngData base64EncodedStringWithOptions:0];
            NSString *txt = [self.activeField.stringValue
                stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
            if (txt.length)
                stashed[@"text"] = txt;
            [self.queue addObject:stashed];
            [self saveQueueToDisk];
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
    if (!self.hasUnverifiedDesktopBatch || self.busy || self.sending || self.recSession ||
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
      if (!rid.length || rect.count != 4)
          return;
      dispatch_async(dispatch_get_main_queue(), ^{
        if ([self.lastNotifiedVerifyId isEqualToString:rid])
            return;
        self.lastNotifiedVerifyId = rid;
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

- (void)triggerPendingVerify:(id)sender {
    NSDictionary *pend = self.pendingVerifyInfo;
    if (!pend)
        return;
    NSString *rid = pend[@"id"] ?: @"";
    NSArray *rect =
        [pend[@"screen_rect"] isKindOfClass:NSArray.class] ? pend[@"screen_rect"] : nil;
    NSString *bid = [pend[@"bundle_id"] isKindOfClass:NSString.class] ? pend[@"bundle_id"] : @"";
    if (!rid.length || rect.count != 4) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        return;
    }
    // Gently restore target app if user switched away while AI was editing
    BOOL switched = NO;
    if (bid.length) {
        NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
        if (![front.bundleIdentifier isEqualToString:bid]) {
            NSArray<NSRunningApplication *> *matches =
                [NSRunningApplication runningApplicationsWithBundleIdentifier:bid];
            if (matches.firstObject) {
                [matches.firstObject activateWithOptions:0];
                switched = YES;
            }
        }
    }
    if (switched) {
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.24 * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{
                         [self captureAndVerifyReviewId:rid screenRect:rect];
                       });
    } else {
        [self captureAndVerifyReviewId:rid screenRect:rect];
    }
}

- (void)captureAndVerifyReviewId:(NSString *)rid screenRect:(NSArray *)rect {
    if (!rid.length || rect.count != 4 || ![self ensureScreenPermission])
        return;
    BOOL wasClientOpen = self.client.isVisible;
    [self.client orderOut:nil];
    [self.dockPanel orderOut:nil];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.04 * NSEC_PER_SEC)),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                     CGRect cgRect = CGRectMake([rect[0] doubleValue], [rect[1] doubleValue],
                                                [rect[2] doubleValue], [rect[3] doubleValue]);
                     NSData *bytes = nil;
                     CGImageRef cg = captureGlobalQuartzRectSCK(cgRect);
                     if (cg) {
                         bytes = pngForCGImage(cg);
                         CGImageRelease(cg);
                     }
                     if (!bytes.length) {
                         NSString *path = [NSTemporaryDirectory()
                             stringByAppendingPathComponent:[NSUUID.UUID.UUIDString
                                                                stringByAppendingString:@".png"]];
                         NSTask *task = [NSTask new];
                         task.launchPath = @"/usr/sbin/screencapture";
                         task.arguments = @[ @"-x", @"-R", [rect componentsJoinedByString:@","], path ];
                         if ([task launchAndReturnError:nil])
                             [task waitUntilExit];
                         bytes = [NSData dataWithContentsOfFile:path];
                         [NSFileManager.defaultManager removeItemAtPath:path error:nil];
                     }
                     if (!bytes.length) {
                         dispatch_async(dispatch_get_main_queue(), ^{
                           if (wasClientOpen)
                               [self.client makeKeyAndOrderFront:nil];
                           [self syncFloatingDock];
                         });
                         return;
                     }
                     NSString *b64 = [bytes base64EncodedStringWithOptions:0];
                     NSDictionary *rep =
                         [self bridge:@{@"client" : @"verify_capture", @"id" : rid, @"png" : b64}];
                     dispatch_async(dispatch_get_main_queue(), ^{
                       if ([rep[@"ok"] boolValue]) {
                           if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
                               self.pendingVerifyInfo = nil;
                               [self layoutFloatingDock];
                           }
                           [self showVerifyModalForReport:rep];
                       } else {
                           if (wasClientOpen)
                               [self.client makeKeyAndOrderFront:nil];
                           alert(L(@"视觉验收失败", @"Verification Failed"),
                                 rep[@"error"] ?: @"");
                       }
                       [self syncFloatingDock];
                     });
                   });
}

- (void)toggleVerifyDiff:(ARActionButton *)sender {
    if (!self.verifyCompareView)
        return;
    self.verifyCompareView.showDiff = !self.verifyCompareView.showDiff;
    sender.activeState = self.verifyCompareView.showDiff;
    [sender setNeedsDisplay:YES];
    [self.verifyCompareView setNeedsDisplay:YES];
    [self.verifyCompareView.window invalidateCursorRectsForView:self.verifyCompareView];
    arHaptic(NSHapticFeedbackPatternAlignment);
}

- (void)recaptureVerify:(id)sender {
    NSString *rid = self.verifyReport[@"id"];
    NSArray *rect = self.verifyReport[@"screen_rect"];
    [self.verifyPanel orderOut:nil];
    if (rid.length && [rect isKindOfClass:NSArray.class] && rect.count == 4)
        [self captureAndVerifyReviewId:rid screenRect:rect];
}

- (void)acceptVerifyNow:(id)sender {
    NSString *rid = self.verifyReport[@"id"] ?: @"";
    [self.verifyPanel orderOut:nil];
    if (!rid.length)
        return;
    if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        [self syncFloatingDock];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      [self bridge:@{@"client" : @"accept_verify", @"id" : rid}];
      dispatch_async(dispatch_get_main_queue(), ^{
        [self flashDockToast:L(@"✓ 视觉验收通过", @"✓ Visual Fix Verified")];
        if (self.showingHistory)
            [self showHistory:nil];
      });
    });
}

- (void)rejectVerifyNow:(id)sender {
    NSString *rid = self.verifyReport[@"id"] ?: @"";
    NSString *reason = self.verifyRejectField.stringValue ?: @"";
    NSString *tgt = self.target ?: @"";
    [self.verifyPanel orderOut:nil];
    if (!rid.length)
        return;
    if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        [self syncFloatingDock];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *rep = [self bridge:@{
          @"client" : @"reject_verify",
          @"id" : rid,
          @"reason" : reason,
          @"target" : tgt
      }];
      dispatch_async(dispatch_get_main_queue(), ^{
        NSString *delivery = rep[@"delivery"] ?: @"";
        BOOL sentToAgent = [delivery isEqual:@"sent"] || [delivery isEqual:@"launched"];
        if (rep[@"markdown"] || rep[@"message"]) {
            self.lastSentMarkdown = rep[@"markdown"] ?: rep[@"message"];
            [self updateLabel];
        }
        if ([rep[@"ok"] boolValue] && sentToAgent) {
            self.lastNotifiedVerifyId = nil;
            self.hasUnverifiedDesktopBatch = YES;
            [self ensureVerifyPollTimer];
            [self flashDockToast:L(@"↺ 已打回让 AI 重修", @"↺ Sent Diff Back to AI")];
        } else if ([rep[@"ok"] boolValue]) {
            NSString *clip = rep[@"markdown"] ?: rep[@"message"] ?: @"";
            if (clip.length) {
                [NSPasteboard.generalPasteboard clearContents];
                [NSPasteboard.generalPasteboard setString:clip forType:NSPasteboardTypeString];
            }
            [self flashDockToast:L(@"✓ 已复制重修说明 MD", @"✓ Copied Reject MD")];
        } else {
            NSString *clip = rep[@"markdown"] ?: rep[@"message"] ?: @"";
            if (clip.length) {
                [NSPasteboard.generalPasteboard clearContents];
                [NSPasteboard.generalPasteboard setString:clip forType:NSPasteboardTypeString];
            }
            alert(L(@"打回重修未送达（已复制 MD）", @"Reject Delivery Failed (MD Copied)"),
                  rep[@"delivery_error"] ?: rep[@"error"]
                      ?: L(@"请检查接收端，或直接粘贴已复制的重修说明。",
                           @"Check target agent or paste the copied reject Markdown."));
        }
        if (self.showingHistory)
            [self showHistory:nil];
      });
    });
}

- (void)showVerifyModalForReport:(NSDictionary *)rep {
    self.verifyReport = rep;
    CGFloat W = 640, H = 540;
    if (!self.verifyPanel) {
        VerifyPanel *p = [[VerifyPanel alloc]
            initWithContentRect:NSMakeRect(0, 0, W, H)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskFullSizeContentView
                        backing:NSBackingStoreBuffered
                          defer:NO];
        p.titleVisibility = NSWindowTitleHidden;
        p.titlebarAppearsTransparent = YES;
        p.movableByWindowBackground = YES;
        p.level = NSFloatingWindowLevel;
        p.hasShadow = YES;
        self.verifyPanel = p;
    }
    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    self.verifyPanel.contentView = bg;

    NSString *verdict = rep[@"verdict"] ?: @"changed";
    BOOL okFix = [verdict isEqual:@"changed"];
    NSColor *vTint = okFix ? NSColor.systemGreenColor : NSColor.systemOrangeColor;
    iconBadge(bg, okFix ? @"checkmark.seal.fill" : @"exclamationmark.triangle.fill", vTint,
              NSMakeRect(20, H - 66, 30, 30));

    NSTextField *tLbl =
        [NSTextField labelWithString:L(@"视觉验收 · Before / After", @"Visual Verification · Before / After")];
    tLbl.frame = NSMakeRect(58, H - 54, 290, 20);
    tLbl.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    tLbl.textColor = NSColor.labelColor;
    [bg addSubview:tLbl];

    NSTextField *sLbl = [NSTextField labelWithString:rep[@"summary"] ?: @""];
    sLbl.frame = NSMakeRect(58, H - 72, W - 210, 16);
    sLbl.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    sLbl.textColor = vTint;
    sLbl.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:sLbl];

    ARActionButton *diffBtn =
        actionBtn(bg, L(@"Diff 热图", @"Diff Map"), NSMakeRect(W - 118, H - 63, 98, 28), self,
                  @selector(toggleVerifyDiff:), ARBtnSecondary, @"square.on.square.dashed");
    diffBtn.cornerRadius = 8;
    self.verifyDiffBtn = diffBtn;

    ARDynamicBox *stageFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 134, W - 40, 320)];
    stageFrame.cornerRadius = 12;
    stageFrame.borderWidth = 1.0;
    stageFrame.borderColor = arCardBorder();
    stageFrame.bgColor = arStageBg();
    stageFrame.wantsLayer = YES;
    stageFrame.layer.masksToBounds = YES;
    ARCompareView *cmp = [[ARCompareView alloc] initWithFrame:NSMakeRect(0, 0, W - 40, 320)];
    if ([rep[@"before_path"] length])
        cmp.beforeImage = [[NSImage alloc] initWithContentsOfFile:rep[@"before_path"]];
    if ([rep[@"after_path"] length])
        cmp.afterImage = [[NSImage alloc] initWithContentsOfFile:rep[@"after_path"]];
    if ([rep[@"diff_path"] length])
        cmp.diffImage = [[NSImage alloc] initWithContentsOfFile:rep[@"diff_path"]];
    [stageFrame addSubview:cmp];
    [bg addSubview:stageFrame];
    self.verifyCompareView = cmp;

    ARDynamicBox *rBox = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    rBox.cornerRadius = 10;
    rBox.borderWidth = 1.0;
    rBox.borderColor = arCardBorder();
    rBox.bgColor = arCardBg();
    [bg addSubview:rBox];
    NSTextField *rField = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 12, W - 64, 22)];
    rField.bordered = NO;
    rField.drawsBackground = NO;
    rField.focusRingType = NSFocusRingTypeNone;
    rField.font = [NSFont systemFontOfSize:13];
    rField.delegate = self;
    rField.placeholderString =
        L(@"拖动滑块对比细节；若不满意可在此补充说明后回车或点「打回重修」…",
          @"Drag slider to inspect changes; add note & press Return or click Reject…");
    [rBox addSubview:rField];
    self.verifyRejectField = rField;

    ARDynamicBox *vFoot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, 62)];
    vFoot.bgColor = arCardBg();
    [bg addSubview:vFoot];
    hairline(vFoot, 0, 61, W);

    actionBtn(vFoot, L(@"重新截取", @"Recapture"), NSMakeRect(20, 15, 98, 32), self,
              @selector(recaptureVerify:), ARBtnSecondary, @"camera.viewfinder")
        .cornerRadius = 8.5;

    ARActionButton *okBtn =
        actionBtn(vFoot, L(@"验收通过", @"Accept Fix"), NSMakeRect(W - 134, 15, 114, 32), self,
                  @selector(acceptVerifyNow:), ARBtnPrimary, @"checkmark.circle.fill");
    okBtn.cornerRadius = 8.5;

    ARActionButton *rejBtn =
        actionBtn(vFoot, L(@"打回重修", @"Reject & Fix"), NSMakeRect(W - 260, 15, 118, 32), self,
                  @selector(rejectVerifyNow:), ARBtnDanger, @"arrow.uturn.backward");
    rejBtn.cornerRadius = 8.5;

    [NSApp activateIgnoringOtherApps:YES];
    [self centerPanelOnActiveScreen:self.verifyPanel];
    [self.verifyPanel makeKeyAndOrderFront:nil];
    arHaptic(NSHapticFeedbackPatternGeneric);
}

- (void)openLocatedSourceFile:(id)sender {
    if (self.composeSourcePath.length &&
        [NSFileManager.defaultManager fileExistsAtPath:self.composeSourcePath]) {
        [NSWorkspace.sharedWorkspace
            activateFileViewerSelectingURLs:@[ [NSURL fileURLWithPath:self.composeSourcePath] ]];
    }
}

- (void)dismissSecretBanner:(id)sender {
    self.pendingSecretRects = nil;
    self.secretBanner.hidden = YES;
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
    self.pendingSecretRects = nil;
    self.secretBanner.hidden = YES;
}

- (void)compose:(NSImage *)img info:(NSMutableDictionary *)info {
    BOOL linked = self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL;
    if (self.target)
        info[@"target"] = self.target;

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
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : @"桌面选区批注";

    CGFloat W = 648, H = 544;
    ComposePanel *panel =
        [[ComposePanel alloc] initWithContentRect:NSMakeRect(0, 0, W, H)
                                        styleMask:NSWindowStyleMaskTitled |
                                                  NSWindowStyleMaskFullSizeContentView
                                          backing:NSBackingStoreBuffered
                                            defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.level = NSFloatingWindowLevel;
    panel.hasShadow = YES;

    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    panel.contentView = bg;

    // Header: branded gradient squircle + title + context + active receiver switcher pill
    ARBadgeIcon *cmpBadge =
        iconBadge(bg, @"viewfinder", arAccentBlue(), NSMakeRect(20, H - 52, 30, 30));
    cmpBadge.brandStyle = YES;
    cmpBadge.cornerRadius = 8.0;

    NSTextField *titleLabel =
        [NSTextField labelWithString:L(@"这里怎么改？", @"What should change?")];
    titleLabel.frame = NSMakeRect(58, H - 40, 240, 20);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];

    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : @"T3"]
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

    NSArray<NSString *> *toolLabels =
        arUseEnglish() ? @[ @"View", @"Arrow", @"Box", @"Pin", @"Pen", @"Text", @"Redact" ]
                       : @[ @"查看", @"箭头", @"框选", @"序号", @"画笔", @"文字", @"打码" ];
    NSArray<NSString *> *toolSyms = @[
        @"cursorarrow", @"arrow.up.right", @"rectangle.dashed", @"1.circle", @"pencil.tip",
        @"textformat", @"checkerboard.rectangle"
    ];
    NSMutableArray<ARActionButton *> *toolBtns = [NSMutableArray array];
    CGFloat tx = 8;
    for (NSInteger i = 0; i < 7; i++) {
        CGFloat tw = arUseEnglish() ? (i == 6 ? 56 : 50) : 50;
        ARActionButton *tb =
            actionBtn(toolBar, toolLabels[i], NSMakeRect(tx, 5, tw, 28), self,
                      @selector(markupToolChanged:), ARBtnGhost, toolSyms[i]);
        tb.tag = i;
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
      if (weakSelf.activeCanvas.shapes.count &&
          (!weakSelf.activeField.stringValue.length ||
           weakSelf.activeField.currentEditor == nil)) {
          [weakSelf markupUndo:nil];
          return YES;
      }
      return NO;
    };

    ARDynamicBox *tSep = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(tbW - 213, 9, 1, 20)];
    tSep.bgColor = arHairlineColor();
    [toolBar addSubview:tSep];

    NSArray<NSColor *> *palette = markupPalette();
    NSMutableArray<NSButton *> *swatches = [NSMutableArray array];
    CGFloat sx = tbW - 204;
    for (NSUInteger i = 0; i < palette.count; i++) {
        ARSwatchButton *sb = [[ARSwatchButton alloc] initWithFrame:NSMakeRect(sx, 8, 22, 22)];
        sb.tag = (NSInteger)i;
        sb.swatchColor = palette[i];
        sb.selectedSwatch = (i == 0);
        sb.target = self;
        sb.action = @selector(markupColorChanged:);
        [toolBar addSubview:sb];
        [swatches addObject:sb];
        sx += 23;
    }
    self.colorSwatchBtns = swatches;

    ARDynamicBox *tSep2 = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(tbW - 105, 9, 1, 20)];
    tSep2.bgColor = arHairlineColor();
    [toolBar addSubview:tSep2];

    ARActionButton *copyImgBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 96, 5, 28, 28), self,
                  @selector(copyAnnotatedImage:), ARBtnGhost, @"photo.on.rectangle");
    copyImgBtn.cornerRadius = 7;
    copyImgBtn.toolTip = L(@"复制带标注图片 (⌘⇧C)", @"Copy Annotated Image (⌘⇧C)");
    self.composeCopyImgBtn = copyImgBtn;

    ARActionButton *undoBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 66, 5, 28, 28), self, @selector(markupUndo:),
                  ARBtnGhost, @"arrow.uturn.backward");
    undoBtn.cornerRadius = 7;
    undoBtn.enabled = NO;
    undoBtn.toolTip = L(@"撤销上一笔 (⌘Z)", @"Undo last stroke (⌘Z)");

    ARActionButton *clearBtn =
        actionBtn(toolBar, @"", NSMakeRect(tbW - 36, 5, 28, 28), self, @selector(markupClear:),
                  ARBtnGhost, @"trash");
    clearBtn.cornerRadius = 7;
    clearBtn.enabled = NO;
    clearBtn.toolTip = L(@"清除全部标注", @"Clear all markup");

    // Studio canvas frame (dynamic Light/Dark border; zero harsh black frame)
    ARDynamicBox *previewFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 210, W - 40, 222)];
    previewFrame.cornerRadius = 12;
    previewFrame.borderWidth = 1.0;
    previewFrame.borderColor = arCardBorder();
    previewFrame.bgColor = arStageBg();
    previewFrame.wantsLayer = YES;
    previewFrame.layer.masksToBounds = YES;
    ARMarkupCanvas *canvas =
        [[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0, 0, W - 40, 222)];
    canvas.image = img;
    canvas.tool = ARMarkupToolArrow;
    canvas.onChange = ^(NSUInteger count) {
      undoBtn.enabled = count > 0;
      clearBtn.enabled = count > 0;
      [undoBtn setNeedsDisplay:YES];
      [clearBtn setNeedsDisplay:YES];
    };
    [previewFrame addSubview:canvas];

    // Auto-redact banner for detected API keys / tokens (dismissible via ×)
    NSView *sBanner = [[NSView alloc] initWithFrame:NSMakeRect(10, 10, 298, 30)];
    sBanner.wantsLayer = YES;
    sBanner.layer.cornerRadius = 8;
    sBanner.layer.backgroundColor = [NSColor colorWithRed:0.14 green:0.11 blue:0.04 alpha:0.94].CGColor;
    sBanner.layer.borderWidth = 1.0;
    sBanner.layer.borderColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.65].CGColor;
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
    self.pendingSecretRects = nil;

    [bg addSubview:previewFrame];
    self.activeCanvas = canvas;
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
        arUseEnglish() ? @[ @"Spacing", @"Copy edit", @"Contrast", @"UI bug", @"Alignment" ]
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
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSString *effOcr = ocrSnap;
      if (!effOcr.length && ![elemSnap[@"text"] length] && ![elemSnap[@"title"] length]) {
          NSString *detected = ocrTextForImage(img);
          if (detected.length)
              effOcr = detected;
      }
      NSDictionary *locPayload = @{
          @"client" : @"locate",
          @"url" : urlSnap,
          @"element" : elemSnap,
          @"ocr_text" : effOcr ?: @"",
          @"document" : docSnap,
      };
      NSDictionary *locRep = [self bridge:locPayload];
      NSArray *cands =
          [locRep[@"candidates"] isKindOfClass:NSArray.class] ? locRep[@"candidates"] : nil;
      NSString *locProj = [locRep[@"project"] isKindOfClass:NSString.class] ? locRep[@"project"] : @"";
      dispatch_async(dispatch_get_main_queue(), ^{
        if (weakSelf.activeCanvas != weakCanvas)
            return;
        if (effOcr.length && ![info[@"ocr_text"] length])
            info[@"ocr_text"] = effOcr;
        if (!cands.count || !weakSelf.composeSourceBtn)
            return;
        NSDictionary *top = cands.firstObject;
        NSString *rel = top[@"path"] ?: @"";
        NSInteger ln = [top[@"line"] integerValue];
        NSInteger pct = (NSInteger)llround([top[@"confidence"] doubleValue] * 100.0);
        if (!rel.length)
            return;
        info[@"source_candidates"] = cands;
        if (locProj.length)
            info[@"source_project"] = locProj;
        weakSelf.composeSourcePath = top[@"abs_path"];
        NSString *shortPath = rel.length > 20 ? [@"…" stringByAppendingString:[rel substringFromIndex:rel.length - 19]] : rel;
        NSString *txt = [NSString stringWithFormat:@"%@:%ld · %ld%%", shortPath, (long)ln, (long)pct];
        weakSelf.composeSourceBtn.title = txt;
        CGFloat availW = MAX(136, (W - 20) - (cx + 4));
        CGFloat pw = MIN(availW, MAX(120, ceil([txt sizeWithAttributes:@{
                                                   NSFontAttributeName : weakSelf.composeSourceBtn.font
                                               }]
                                                        .width) +
                                                   32));
        NSRect pf = weakSelf.composeSourceBtn.frame;
        weakSelf.composeSourceBtn.frame = NSMakeRect(W - 20 - pw, pf.origin.y, pw, pf.size.height);
        weakSelf.composeSourceBtn.hidden = NO;
        [weakSelf.composeSourceBtn setNeedsDisplay:YES];
      });
    });

    // Async on-device Vision scan for leaked API keys / tokens inside the crop
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSArray<NSValue *> *found = arDetectSecretRects(img);
      if (!found.count)
          return;
      dispatch_async(dispatch_get_main_queue(), ^{
        if (weakSelf.activeCanvas != weakCanvas || !weakSelf.secretBanner)
            return;
        weakSelf.pendingSecretRects = found;
        weakSelf.secretLabel.stringValue = [NSString
            stringWithFormat:L(@"⚠ 检测到 %lu 处疑似密钥", @"⚠ %lu secret(s) detected"),
                             (unsigned long)found.count];
        weakSelf.secretBanner.hidden = NO;
      });
    });

    // Elevated input card
    ARDynamicBox *fieldBox = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 76, W - 40, 88)];
    fieldBox.cornerRadius = 10;
    fieldBox.borderWidth = 1.0;
    fieldBox.borderColor = arCardBorder();
    fieldBox.bgColor = arCardBg();
    [bg addSubview:fieldBox];

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 8, W - 64, 72)];
    field.bordered = NO;
    field.drawsBackground = NO;
    field.focusRingType = NSFocusRingTypeNone;
    field.font = [NSFont systemFontOfSize:13.5];
    field.usesSingleLineMode = NO;
    field.lineBreakMode = NSLineBreakByWordWrapping;
    field.cell.wraps = YES;
    field.cell.scrollable = NO;
    field.stringValue = info[@"text"] ?: @"";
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
    hairline(cmpFooter, 0, 61, W);

    NSString *sendTitle = [self composeSendTitleForLinked:linked];
    ARActionButton *sendBtn =
        actionBtn(cmpFooter, sendTitle, NSMakeRect(W - 144, 15, 124, 32), self,
                  @selector(submitComposer:), ARBtnPrimary, @"paperplane.fill");
    sendBtn.cornerRadius = 8.5;
    sendBtn.keyEquivalent = @"\r";
    self.composeSendBtn = sendBtn;

    ARActionButton *queueBtn =
        actionBtn(cmpFooter, L(@"加入队列", @"Queue"), NSMakeRect(W - 246, 15, 94, 32), self,
                  @selector(queueComposer:), ARBtnSecondary, @"tray.and.arrow.down");
    queueBtn.cornerRadius = 8.5;
    self.composeQueueBtn = queueBtn;

    ARActionButton *mdBtn =
        actionBtn(cmpFooter, L(@"仅复制 MD", @"Copy MD"), NSMakeRect(W - 356, 15, 102, 32), self,
                  @selector(copyMarkdownComposer:), ARBtnSecondary, @"doc.on.doc");
    mdBtn.cornerRadius = 8.5;
    self.composeMdBtn = mdBtn;
    [self reflowComposeFooterForLinked:linked];

    ARActionButton *cancelBtn =
        actionBtn(cmpFooter, L(@"取消", @"Cancel"), NSMakeRect(20, 15, 72, 32), self,
                  @selector(cancelComposer:), ARBtnSubtle, nil);
    cancelBtn.cornerRadius = 8.5;

    panel.initialFirstResponder = field;
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    while (YES) {
        NSModalResponse code = [NSApp runModalForWindow:panel];
        if (code == NSAlertSecondButtonReturn) {
            [panel orderOut:nil];
            self.activeCanvas = nil;
            self.activeField = nil;
            self.composeValLabel = nil;
            return;
        }
        NSString *text = [field.stringValue
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (!text.length || text.length > 4000) {
            valLabel.stringValue =
                !text.length ? @"请填写修改意见后再发送或加入队列" : @"批注内容超过 4000 字上限";
            NSBeep();
            [panel makeFirstResponder:field];
            continue;
        }
        [canvas commitInlineText];
        BOOL hadMarkup = canvas.shapes.count > 0;
        NSImage *finalImg = [canvas renderedImage] ?: img;
        if (!finalImg) {
            valLabel.stringValue = @"截图编码失败，请重新框选。";
            NSBeep();
            continue;
        }
        // Dismiss compose modal IMMEDIATELY (<1 ms!) and encode off the Main Thread for Send/Copy
        [panel orderOut:nil];
        self.activeCanvas = nil;
        self.activeField = nil;
        self.composeValLabel = nil;

        info[@"text"] = text;
        if (code == NSAlertThirdButtonReturn) {
            NSSize origPx = NSZeroSize;
            NSString *vMode = self.tokenSavings[@"vision_mode"] ?: @"balanced";
            NSData *pngData = pngForAIImage(finalImg, vMode, &origPx);
            if (pngData.length) {
                info[@"png"] = [pngData base64EncodedStringWithOptions:0];
                if (origPx.width > 0 && origPx.height > 0)
                    info[@"orig_size"] = @[ @((NSInteger)origPx.width), @((NSInteger)origPx.height) ];
            }
            if (hadMarkup) {
                NSData *rawPng = pngForAIImage(img, vMode, NULL);
                if (rawPng.length)
                    info[@"raw_png"] = [rawPng base64EncodedStringWithOptions:0];
            }
            [self.queue addObject:info];
            [self saveQueueToDisk];
            [self updateBadgeTitle];
            if (self.queueWindow.isVisible)
                [self redrawQueueWindow];
            return;
        }
        info[@"_pending_image"] = finalImg;
        if (hadMarkup)
            info[@"_pending_raw_image"] = img;
        if (code == ARComposeCopyMarkdown) {
            [self dispatchItems:@[ info ] forceCopy:YES];
            return;
        }
        NSMutableArray *batch = [self.queue mutableCopy];
        [batch addObject:info];
        [self.queue removeAllObjects];
        [self saveQueueToDisk];
        [self.queueWindow orderOut:nil];
        [self dispatchItems:batch forceCopy:NO];
        return;
    }
}

- (void)manageQueue:(id)sender {
    if (self.busy || self.sending || !self.queue.count)
        return;
    if (!self.queueWindow) {
        self.queueWindow = [[ARClientWindow alloc]
            initWithContentRect:NSMakeRect(0, 0, 540, 340)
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
    CGFloat W = 540;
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
    caption(root, L(@"合并后作为同一批次发给 AI", @"Sent together as one batch"),
            NSMakeRect(58, 53, 240, 15), 11.5, NO);

    BOOL linked = self.target.length > 0;
    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : @"T3"]
               : L(@"手动复制", @"Copy MD");
    NSFont *qbf = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat bw = MIN(200, MAX(84, ceil([agentTag sizeWithAttributes:@{NSFontAttributeName : qbf}].width) + 34));
    ARActionButton *qSwitch =
        actionBtn(root, agentTag, NSMakeRect(W - bw - 20, 36, bw, 24), self,
                  @selector(showComposeReceiverMenu:), linked ? ARBtnTint : ARBtnSubtle,
                  @"chevron.down");
    qSwitch.cornerRadius = 12;
    qSwitch.font = qbf;
    qSwitch.symbolTrailing = YES;
    qSwitch.symbolPointSize = 9.5;
    qSwitch.toolTip = L(@"点击 1 秒切换接收 Agent 或会话", @"Click to switch receiver agent/chat");

    NSScrollView *list = scroller(root, NSMakeRect(20, 80, W - 40, listAreaH));
    NSView *doc = list.documentView;
    CGFloat rowW = W - 40;
    NSInteger n = 0;
    for (NSDictionary *entry in self.queue) {
        ARCardView *card = cardBox(doc, NSMakeRect(0, n * 74, rowW, 66));
        card.cornerRadius = 10;

        NSImage *thumb = nil;
        if (entry[@"png"]) {
            NSData *raw = [[NSData alloc] initWithBase64EncodedString:entry[@"png"] options:0];
            if (raw)
                thumb = [[NSImage alloc] initWithData:raw];
        }
        NSImageView *iv = [[NSImageView alloc] initWithFrame:NSMakeRect(10, 11, 64, 44)];
        iv.image = thumb ?: [NSImage imageWithSystemSymbolName:@"video.fill" accessibilityDescription:nil];
        iv.imageScaling = thumb ? NSImageScaleProportionallyUpOrDown : NSImageScaleProportionallyDown;
        iv.wantsLayer = YES;
        iv.layer.cornerRadius = 7;
        iv.layer.backgroundColor = arStageBg().CGColor;
        iv.layer.borderWidth = 0.8;
        iv.layer.borderColor = arCardBorder().CGColor;
        iv.layer.masksToBounds = YES;
        [card addSubview:iv];

        NSString *txt = entry[@"text"];
        if (!txt.length)
            txt = entry[@"video_path"] ? L(@"选区录屏（无附加文字）", @"Screen recording")
                                       : L(@"桌面批注", @"Desktop annotation");
        caption(card, txt, NSMakeRect(84, 12, rowW - 134, 19), 13, YES);
        NSString *ctx = entry[@"element_label"] ?: entry[@"url"] ?: entry[@"application"]
                            ?: L(@"桌面选区", @"Screen region");
        caption(card, ctx, NSMakeRect(84, 35, rowW - 134, 16), 11.5, NO);

        ARActionButton *del =
            actionBtn(card, @"", NSMakeRect(rowW - 38, 19, 28, 28), self,
                      @selector(removeQueueItem:), ARBtnGhost, @"trash");
        del.tag = n;
        del.cornerRadius = 7;
        del.toolTip = L(@"移除此条", @"Remove item");
        n++;
    }
    doc.frame = NSMakeRect(0, 0, W - 40, MAX(listAreaH, n * 74));

    ARDynamicBox *foot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, H - 58, W, 58)];
    foot.flippedCoords = YES;
    foot.bgColor = arCardBg();
    [root addSubview:foot];
    hairline(foot, 0, 0, W);

    actionBtn(foot, L(@"清空全部", @"Clear All"), NSMakeRect(20, 14, 96, 30), self,
              @selector(clearQueueAll:), ARBtnDanger, @"trash");
    ARActionButton *sendAll =
        actionBtn(foot,
                  [NSString stringWithFormat:L(@"发送全部 (%lu)", @"Send All (%lu)"),
                                             (unsigned long)count],
                  NSMakeRect(W - 150, 14, 130, 30), self, @selector(sendQueueFromSheet:),
                  ARBtnPrimary, @"paperplane.fill");
    sendAll.cornerRadius = 8.5;
    sendAll.keyEquivalent = @"\r";
    sendAll.enabled = count > 0;
}

- (void)removeQueueItem:(NSButton *)btn {
    if (btn.tag < 0 || btn.tag >= (NSInteger)self.queue.count)
        return;
    NSDictionary *entry = self.queue[btn.tag];
    if ([entry[@"video_path"] length])
        [NSFileManager.defaultManager removeItemAtPath:entry[@"video_path"] error:nil];
    [self.queue removeObjectAtIndex:btn.tag];
    [self saveQueueToDisk];
    [self updateBadgeTitle];
    [self syncFloatingDock];
    if (!self.queue.count)
        [self.queueWindow orderOut:nil];
    else
        [self redrawQueueWindow];
}

- (void)clearQueueAll:(id)sender {
    [self cleanupQueueVideos];
    [self.queue removeAllObjects];
    [self saveQueueToDisk];
    [self updateBadgeTitle];
    [self syncFloatingDock];
    [self.queueWindow orderOut:nil];
}

- (void)sendQueueFromSheet:(id)sender {
    [self.queueWindow orderOut:nil];
    [self sendQueue:nil];
}

- (NSDictionary *)bridge:(NSDictionary *)info {
    NSData *reqData = [NSJSONSerialization dataWithJSONObject:info options:0 error:nil];
    int64_t timeoutSec =
        ([info[@"client"] isEqual:@"apply_update"] || [info[@"client"] isEqual:@"setup_signing"])
            ? 180
            : (info[@"client"] || info[@"prewarm"] ? 15 : 48);

    // Fast path: reuse warm local uvicorn server over HTTP Keep-Alive (~1.5 ms vs ~240 ms cold Python)
    if (reqData && self.rpcSession) {
        NSString *portEnv = NSProcessInfo.processInfo.environment[@"AGENTREVIEW_PORT"];
        NSInteger port = portEnv.integerValue;
        if (port <= 0 || port > 65535)
            port = 7823;
        NSURL *rpcURL = [NSURL
            URLWithString:[NSString stringWithFormat:@"http://127.0.0.1:%ld/api/client/rpc",
                                                     (long)port]];
        NSMutableURLRequest *req =
            [NSMutableURLRequest requestWithURL:rpcURL
                                    cachePolicy:NSURLRequestReloadIgnoringLocalCacheData
                                timeoutInterval:(NSTimeInterval)timeoutSec];
        req.HTTPMethod = @"POST";
        [req setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
        [req setValue:@"1" forHTTPHeaderField:@"X-Review"];
        req.HTTPBody = reqData;

        __block NSData *httpData = nil;
        __block NSInteger statusCode = 0;
        dispatch_semaphore_t httpSem = dispatch_semaphore_create(0);
        NSURLSessionDataTask *httpTask = [self.rpcSession
            dataTaskWithRequest:req
              completionHandler:^(NSData *data, NSURLResponse *resp, NSError *err) {
                if (!err && [resp isKindOfClass:NSHTTPURLResponse.class]) {
                    statusCode = ((NSHTTPURLResponse *)resp).statusCode;
                    if (statusCode == 200)
                        httpData = data;
                }
                dispatch_semaphore_signal(httpSem);
              }];
        [httpTask resume];
        if (dispatch_semaphore_wait(
                httpSem, dispatch_time(DISPATCH_TIME_NOW, (timeoutSec + 2) * NSEC_PER_SEC)) == 0 &&
            statusCode == 200 && httpData.length) {
            id parsed = [NSJSONSerialization JSONObjectWithData:httpData options:0 error:nil];
            if ([parsed isKindOfClass:NSDictionary.class])
                return parsed;
        } else {
            [httpTask cancel];
        }
    }
    if (info[@"prewarm"])
        return nil;

    // Fallback: cold Python subprocess when local server is not yet running (e.g. cold boot or tests)
    NSTask *task = [NSTask new];
    task.launchPath = self.pythonPath ?: resolvePythonPath();
    task.arguments = @[ @"-I", @"-m", @"agentreview.desktop" ];
    NSPipe *inPipe = [NSPipe pipe], *outPipe = [NSPipe pipe];
    task.standardInput = inPipe;
    task.standardOutput = outPipe;
    if (![task launchAndReturnError:nil])
        return @{@"error" : @"无法启动本地桥接进程"};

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
        return @{@"error" : @"操作超时，请检查本地服务或目标 Agent 状态"};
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
            NSString *json = [NSString
                stringWithFormat:@"{\"screen\":%d,\"accessibility\":%d,\"displays\":%lu}\n",
                                 CGPreflightScreenCaptureAccess(), AXIsProcessTrusted(),
                                 (unsigned long)NSScreen.screens.count];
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
        if (fd < 0 || flock(fd, LOCK_EX | LOCK_NB) != 0)
            return 3;
        desk.lockFd = fd;
        NSApp.delegate = desk;
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp run];
    }
    return 0;
}
