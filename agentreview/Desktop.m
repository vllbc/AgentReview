#import <AVFoundation/AVFoundation.h>
#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <CoreMedia/CoreMedia.h>
#import <sys/file.h>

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
             @"com.apple.systempreferences", @"com.apple.finder"
         ]) {
        if ([bid isEqualToString:excluded])
            return NO;
    }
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

static NSDictionary *inspectElementAt(AXUIElementRef appRef, NSPoint quartzPt, NSRect winQuartz) {
    if (!appRef)
        return nil;
    AXUIElementRef hit = NULL;
    if (AXUIElementCopyElementAtPosition(appRef, (float)quartzPt.x, (float)quartzPt.y, &hit) !=
            kAXErrorSuccess ||
        !hit)
        return nil;
    id hitObj = CFBridgingRelease(hit);
    AXUIElementRef el = (__bridge AXUIElementRef)hitObj;

    NSRect r = NSZeroRect;
    // Walk up briefly if the leaf has no valid geometry
    id cur = hitObj;
    for (int i = 0; i < 4 && cur; i++) {
        el = (__bridge AXUIElementRef)cur;
        if (axRect(el, &r) && r.size.width >= 6 && r.size.height >= 6)
            break;
        r = NSZeroRect;
        cur = axAttr(el, kAXParentAttribute);
    }
    if (NSIsEmptyRect(r))
        return nil;

    // Avoid snapping to the entire window/webarea canvas
    if (!NSIsEmptyRect(winQuartz)) {
        CGFloat winArea = winQuartz.size.width * winQuartz.size.height;
        CGFloat elArea = r.size.width * r.size.height;
        if (winArea > 0 && elArea > winArea * 0.82)
            return nil;
    }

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

@interface ComposePanel : NSPanel
@end
@implementation ComposePanel
- (BOOL)canBecomeKeyWindow {
    return YES;
}
- (void)cancelOperation:(id)sender {
    [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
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
    [[NSColor colorWithWhite:1 alpha:.64] setFill];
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
    NSScreen *screen = self.window.screen ?: NSScreen.mainScreen;
    NSRect v = screen.visibleFrame, f = self.window.frame;
    CGFloat x = (NSMinX(f) - NSMinX(v) - 12) / MAX(1, v.size.width - f.size.width - 24);
    CGFloat y = (NSMinY(f) - NSMinY(v) - 12) / MAX(1, v.size.height - f.size.height - 24);
    [NSUserDefaults.standardUserDefaults
        setObject:@{@"display" : screen.deviceDescription[@"NSScreenNumber"], @"x" : @(x), @"y" : @(y)}
           forKey:DockPlacement];
    [self.window setFrameOrigin:dockPosition(v, f.size, x, y)];
}
@end

@interface DockPillButton : NSButton
@property(strong) NSColor *fillColor;
@property(strong) NSColor *hoverColor;
@property(strong) NSColor *textColor;
@property(copy) NSString *pillTitle;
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
    if (bg && bg.alphaComponent > 0.001) {
        [bg setFill];
        [[NSBezierPath bezierPathWithRoundedRect:self.bounds xRadius:13 yRadius:13] fill];
    }
    NSString *text = self.pillTitle ?: @"";
    if (!text.length)
        return;
    NSFont *font = self.isMonospace
                       ? [NSFont monospacedDigitSystemFontOfSize:12 weight:NSFontWeightSemibold]
                       : [NSFont systemFontOfSize:12 weight:NSFontWeightSemibold];
    NSDictionary *attrs = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : self.textColor ?: NSColor.whiteColor,
    };
    NSSize sz = [text sizeWithAttributes:attrs];
    NSPoint pt = NSMakePoint(floor((self.bounds.size.width - sz.width) / 2.0),
                             floor((self.bounds.size.height - sz.height) / 2.0));
    [text drawAtPoint:pt withAttributes:attrs];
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

@interface Shade : NSView
@property NSRect hole;
@property NSRect hoverRect;
@property(copy) NSString *hoverLabel;
@property(copy) NSString *hintText;
@end
@implementation Shade
- (void)drawRect:(NSRect)dirty {
    BOOL hasDrag = !NSIsEmptyRect(self.hole);
    BOOL hasHover = !hasDrag && !NSIsEmptyRect(self.hoverRect);

    [[NSColor colorWithWhite:0 alpha:(hasDrag ? 0.30 : 0.16)] setFill];
    NSRectFill(self.bounds);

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
            NSDictionary *attrs = @{
                NSFontAttributeName : [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold],
                NSForegroundColorAttributeName : NSColor.whiteColor,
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

    NSString *hint = self.hintText.length ? self.hintText : @"点击选元素 · 拖拽自由框选 · Esc 取消";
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
}
@end

@interface Desk : NSObject <NSApplicationDelegate, NSMenuDelegate, AVCaptureFileOutputRecordingDelegate>
@property(strong) NSStatusItem *item;
@property(copy) NSString *target;
@property(copy) NSString *label;
@property(copy) NSString *pythonPath;
@property(strong) NSMenuItem *settings;
@property(strong) NSMenuItem *dockToggleItem;
@property(strong) NSMenuItem *queueSendItem;
@property(strong) NSMenuItem *recordMenuItem;
@property(strong) NSMenuItem *screenPermItem;
@property(strong) NSMenuItem *accessPermItem;
@property(strong) NSMutableArray<NSMutableDictionary *> *queue;
@property(strong) NSRunningApplication *lastTargetApp;
@property(strong) DockPanel *dockPanel;
@property(strong) DockGrip *grip;
@property(strong) DockPillButton *dockPickBtn;
@property(strong) DockPillButton *dockRecBtn;
@property(strong) DockPillButton *dockSendBtn;
@property(strong) DockPillButton *dockCloseBtn;
@property(strong) NSTimer *dockTimer;
@property(strong) AVCaptureSession *recSession;
@property(strong) AVCaptureMovieFileOutput *recOutput;
@property(copy) NSString *recPath;
@property(strong) NSMutableDictionary *recInfo;
@property(strong) NSDate *recStartDate;
@property(strong) NSTimer *recTimer;
@property int lockFd;
@property BOOL dockEnabled;
@property BOOL dockDismissed;
@property BOOL busy;
@property BOOL sending;
@end

static NSString *resolvePythonPath(void) {
    NSString *envPy = NSProcessInfo.processInfo.environment[@"AR_PYTHON"];
    if (envPy.length && [NSFileManager.defaultManager isExecutableFileAtPath:envPy])
        return envPy;
    NSString *plistPy = [NSBundle.mainBundle objectForInfoDictionaryKey:@"ARPythonPath"];
    if ([plistPy isKindOfClass:NSString.class] && plistPy.length &&
        [NSFileManager.defaultManager isExecutableFileAtPath:plistPy])
        return plistPy;
    NSString *home = NSHomeDirectory();
    for (NSString *cand in @[
             [home stringByAppendingPathComponent:@".local/share/agentreview/.venv/bin/python"],
             [home stringByAppendingPathComponent:@"agentreview/.venv/bin/python"],
             @"/opt/homebrew/bin/python3",
             @"/usr/local/bin/python3",
         ]) {
        if ([NSFileManager.defaultManager isExecutableFileAtPath:cand])
            return cand;
    }
    return @"/usr/bin/python3";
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

static NSData *pngFor(NSImage *img) {
    NSBitmapImageRep *rep = [NSBitmapImageRep imageRepWithData:img.TIFFRepresentation];
    return [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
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
        _lockFd = -1;
        id savedDock = [NSUserDefaults.standardUserDefaults objectForKey:@"ARDockEnabled"];
        _dockEnabled = savedDock ? [savedDock boolValue] : YES;
    }
    return self;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.pythonPath = resolvePythonPath();
    EventTypeSpec type = {kEventClassKeyboard, kEventHotKeyPressed};
    EventHotKeyRef refA = NULL, refR = NULL;
    if (InstallApplicationEventHandler(hotKey, 1, &type, NULL, NULL) ||
        RegisterEventHotKey(kVK_ANSI_A, optionKey | shiftKey, (EventHotKeyID){'ARvw', 1},
                            GetApplicationEventTarget(), 0, &refA))
        exit(2);
    RegisterEventHotKey(kVK_ANSI_R, optionKey | shiftKey, (EventHotKeyID){'ARvw', 2},
                        GetApplicationEventTarget(), 0, &refR);

    self.item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
    self.item.button.image = statusIcon();
    self.item.button.imagePosition = NSImageLeft;
    self.item.button.title = @"";
    self.item.button.toolTip = @"AgentReview · ⌥⇧A 批注 · ⌥⇧R 录屏";

    NSMenu *menu = [NSMenu new];
    menu.delegate = self;
    [menu addItemWithTitle:@"点选 / 框选批注    ⌥⇧A" action:@selector(capture:) keyEquivalent:@""].target =
        self;
    self.recordMenuItem =
        [menu addItemWithTitle:@"选区录屏给 AI    ⌥⇧R" action:@selector(toggleRecord:) keyEquivalent:@""];
    self.recordMenuItem.target = self;
    self.queueSendItem =
        [menu addItemWithTitle:@"发送待发队列 (0)" action:@selector(sendQueue:) keyEquivalent:@""];
    self.queueSendItem.target = self;
    self.queueSendItem.hidden = YES;
    [menu addItemWithTitle:@"从剪贴板批注" action:@selector(pasteShot:) keyEquivalent:@""].target =
        self;
    [menu addItem:NSMenuItem.separatorItem];

    self.target = NSProcessInfo.processInfo.environment[@"AR_TARGET"];
    self.label = NSProcessInfo.processInfo.environment[@"AR_LABEL"] ?: @"自动适配";
    self.settings = [menu addItemWithTitle:@"" action:@selector(configure:) keyEquivalent:@""];
    self.settings.target = self;
    [menu addItemWithTitle:@"开启新对话" action:@selector(resetSession:) keyEquivalent:@""].target =
        self;
    [menu addItemWithTitle:@"打开 AgentReview 工作台…" action:@selector(openHub:) keyEquivalent:@""]
        .target = self;
    self.dockToggleItem =
        [menu addItemWithTitle:@"" action:@selector(toggleDockEnabled:) keyEquivalent:@""];
    self.dockToggleItem.target = self;
    [menu addItemWithTitle:@"恢复悬浮条自动定位" action:@selector(resetPlacement:) keyEquivalent:@""].target=self;
    [menu addItem:NSMenuItem.separatorItem];

    self.screenPermItem =
        [menu addItemWithTitle:@"" action:@selector(openScreenSettings:) keyEquivalent:@""];
    self.screenPermItem.target = self;
    self.accessPermItem = [menu addItemWithTitle:@"" action:@selector(access:) keyEquivalent:@""];
    self.accessPermItem.target = self;
    [menu addItem:NSMenuItem.separatorItem];

    [menu addItemWithTitle:@"重启 AgentReview" action:@selector(relaunch:) keyEquivalent:@""].target =
        self;
    [menu addItemWithTitle:@"退出 AgentReview" action:@selector(quit:) keyEquivalent:@""].target =
        self;
    [self updateLabel];
    [self refreshPermissionMenu];
    if (getenv("AR_MANUAL_ONLY"))
        self.settings.action = NULL;
    self.item.menu = menu;

    [self setupFloatingDock];
    [NSWorkspace.sharedWorkspace.notificationCenter
        addObserver:self
           selector:@selector(workspaceAppChanged:)
               name:NSWorkspaceDidActivateApplicationNotification
             object:nil];
    self.dockTimer = [NSTimer scheduledTimerWithTimeInterval:0.6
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
                [self updateLabel];
                if ([reply[@"first_run"] boolValue])
                    [self configure:nil];
            }
          });
        });
    } else if (getenv("AR_FIRST_RUN")) {
        [self performSelector:@selector(configure:) withObject:nil afterDelay:0.2];
    }
    [self syncFloatingDock];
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

    NSView *pill = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 224, 38)];
    pill.wantsLayer = YES;
    pill.layer.cornerRadius = 19;
    pill.layer.backgroundColor = [NSColor colorWithRed:0.094 green:0.094 blue:0.106 alpha:0.93].CGColor;
    pill.layer.borderWidth = 1.0;
    pill.layer.borderColor = [NSColor colorWithWhite:1.0 alpha:0.16].CGColor;
    self.dockPanel.contentView = pill;
    self.grip=[[DockGrip alloc] initWithFrame:NSMakeRect(0,0,25,38)];
    self.grip.toolTip=@"拖动悬浮条 · 菜单栏可恢复自动定位";
    [pill addSubview:self.grip];

    self.dockPickBtn = makeDockButton(@"◎ 批注", self, @selector(capture:),
                                      [NSColor colorWithWhite:1 alpha:0.13],
                                      [NSColor colorWithWhite:1 alpha:0.24], NSColor.whiteColor);
    self.dockRecBtn = makeDockButton(@"● 录制", self, @selector(toggleRecord:),
                                     NSColor.clearColor, [NSColor colorWithWhite:1 alpha:0.14],
                                     [NSColor colorWithWhite:0.93 alpha:1.0]);
    self.dockSendBtn = makeDockButton(
        @"发送", self, @selector(sendQueue:),
        [NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0],
        [NSColor colorWithRed:0.114 green:0.306 blue:0.847 alpha:1.0], NSColor.whiteColor);
    self.dockCloseBtn = makeDockButton(@"×", self, @selector(snoozeDock:), NSColor.clearColor,
                                       [NSColor colorWithWhite:1 alpha:0.14],
                                       [NSColor colorWithWhite:0.68 alpha:1.0]);

    [pill addSubview:self.dockPickBtn];
    [pill addSubview:self.dockRecBtn];
    [pill addSubview:self.dockSendBtn];
    [pill addSubview:self.dockCloseBtn];
    [self layoutFloatingDock];
}

- (void)layoutFloatingDock {
    if (!self.dockPanel)
        return;
    BOOL recording = self.recSession != nil;
    NSUInteger qCount = self.queue.count;

    self.dockPanel.contentView.layer.borderColor =
        recording ? [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:0.85].CGColor
                  : [NSColor colorWithWhite:1.0 alpha:0.16].CGColor;

    CGFloat x = 25;
    if (!recording) {
        self.dockPickBtn.hidden = NO;
        self.dockPickBtn.frame = NSMakeRect(x, 6, 72, 26);
        x += 76;
    } else {
        self.dockPickBtn.hidden = YES;
    }

    if (recording) {
        NSInteger elapsed =
            self.recStartDate
                ? (NSInteger)[[NSDate date] timeIntervalSinceDate:self.recStartDate]
                : 0;
        self.dockRecBtn.pillTitle =
            [NSString stringWithFormat:@"■ 停止 %@", formatDurationSec(elapsed)];
        self.dockRecBtn.isMonospace = YES;
        self.dockRecBtn.fillColor = [NSColor colorWithRed:0.863 green:0.149 blue:0.149 alpha:1.0];
        self.dockRecBtn.hoverColor = [NSColor colorWithRed:0.725 green:0.110 blue:0.110 alpha:1.0];
        self.dockRecBtn.textColor = NSColor.whiteColor;
        self.dockRecBtn.frame = NSMakeRect(x, 6, 102, 26);
        [self.dockRecBtn setNeedsDisplay:YES];
        x += 106;
    } else {
        self.dockRecBtn.pillTitle = @"● 录制";
        self.dockRecBtn.isMonospace = NO;
        self.dockRecBtn.fillColor = NSColor.clearColor;
        self.dockRecBtn.hoverColor = [NSColor colorWithWhite:1 alpha:0.14];
        self.dockRecBtn.textColor = [NSColor colorWithWhite:0.93 alpha:1.0];
        self.dockRecBtn.frame = NSMakeRect(x, 6, 66, 26);
        [self.dockRecBtn setNeedsDisplay:YES];
        x += 70;
    }

    if (qCount > 0 && !recording) {
        self.dockSendBtn.hidden = NO;
        self.dockSendBtn.pillTitle = [NSString stringWithFormat:@"发送 (%lu)", (unsigned long)qCount];
        self.dockSendBtn.frame = NSMakeRect(x, 6, 76, 26);
        [self.dockSendBtn setNeedsDisplay:YES];
        x += 80;
    } else {
        self.dockSendBtn.hidden = YES;
    }

    self.dockCloseBtn.hidden = recording;
    if (!recording) {
        self.dockCloseBtn.frame = NSMakeRect(x, 6, 24, 26);
        x += 30;
    }

    NSRect frame = self.dockPanel.frame;
    CGFloat rightEdge = NSMaxX(frame);
    frame.size.width = x;
    frame.size.height = 38;
    if (rightEdge > 0)
        frame.origin.x = rightEdge - x;
    [self.dockPanel setFrame:frame display:YES];
    self.dockPanel.contentView.frame = NSMakeRect(0, 0, x, 38);
}

- (void)resetPlacement:(id)sender {
    [NSUserDefaults.standardUserDefaults removeObjectForKey:DockPlacement];
    self.dockDismissed = NO;
    self.dockEnabled = YES;
    [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"ARDockEnabled"];
    [self refreshPermissionMenu];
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
    if (self.busy) {
        [self.dockPanel orderOut:nil];
        return;
    }

    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (front && ![front.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        self.lastTargetApp = front;
    NSRunningApplication *target = self.lastTargetApp ?: front;

    BOOL recording = self.recSession != nil;
    BOOL hasQueue = self.queue.count > 0;
    BOOL autoShow = self.dockEnabled && !self.dockDismissed && isDockAllowedApp(target);
    if (!recording && !hasQueue && !autoShow) {
        [self.dockPanel orderOut:nil];
        return;
    }
    if (self.dockDismissed && !recording) {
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
    // Anchor cleanly to the focused window's bottom-right corner when AX is trusted
    if (!pos && AXIsProcessTrusted() && target) {
        AXUIElementRef appEl = AXUIElementCreateApplication(target.processIdentifier);
        id win = axAttr(appEl, kAXFocusedWindowAttribute);
        CFRelease(appEl);
        NSRect winQ = NSZeroRect;
        if (win && axRect((__bridge AXUIElementRef)win, &winQ) && winQ.size.width > 300 &&
            winQ.size.height > 200) {
            CGFloat primaryTop = NSMaxY(NSScreen.screens.firstObject.frame);
            NSRect winAppKit =
                NSMakeRect(winQ.origin.x, primaryTop - NSMaxY(winQ), winQ.size.width, winQ.size.height);
            origin = NSMakePoint(NSMaxX(winAppKit) - w - 16, winAppKit.origin.y + 16);
            // Clamp to the screen containing this window
            for (NSScreen *s in NSScreen.screens) {
                if (NSIntersectsRect(s.frame, winAppKit)) {
                    vis = s.visibleFrame;
                    break;
                }
            }
        }
    }

    origin.x = MAX(vis.origin.x + 12, MIN(origin.x, NSMaxX(vis) - w - 12));
    origin.y = MAX(vis.origin.y + 12, MIN(origin.y, NSMaxY(vis) - h - 12));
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
    [self syncFloatingDock];
}

- (void)menuWillOpen:(NSMenu *)menu {
    [self refreshPermissionMenu];
}

- (void)refreshPermissionMenu {
    BOOL hasScreen = CGPreflightScreenCaptureAccess();
    BOOL hasAccess = AXIsProcessTrusted();
    self.screenPermItem.title = hasScreen ? @"✓ 屏幕录制权限已开启" : @"⚠ 开启屏幕录制权限…";
    self.accessPermItem.title = hasAccess ? @"✓ 元素识别与路径定位已开启" : @"⚠ 开启元素识别权限（辅助功能）…";
    self.dockToggleItem.title =
        (self.dockEnabled && !self.dockDismissed) ? @"✓ 自动显示窗口悬浮条" : @"显示窗口悬浮条";
    self.recordMenuItem.title =
        self.recSession ? @"■ 停止当前录屏    ⌥⇧R" : @"选区录屏给 AI    ⌥⇧R";
    if (self.queue.count > 0) {
        self.queueSendItem.hidden = NO;
        self.queueSendItem.title = [NSString
            stringWithFormat:@"立即发送待发队列 (%lu 条)", (unsigned long)self.queue.count];
    } else {
        self.queueSendItem.hidden = YES;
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
    if (self.sending)
        return;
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
    self.settings.title = [NSString stringWithFormat:@"接收批注 · %@…", self.label];
    self.item.button.toolTip = [NSString stringWithFormat:@"AgentReview · %@ · ⌥⇧A", self.label];
}

- (void)configure:(id)sender {
    if (self.busy || self.sending || self.recSession || getenv("AR_MANUAL_ONLY"))
        return;
    if (self.queue.count) {
        NSAlert *confirm = [NSAlert new];
        confirm.messageText = @"切换待发批注的接收者？";
        confirm.informativeText = @"选定新的接收者后，队列里的批注也会一起切换。";
        [confirm addButtonWithTitle:@"继续选择"];
        [confirm addButtonWithTitle:@"取消"];
        if ([confirm runModal] != NSAlertFirstButtonReturn)
            return;
    }
    self.busy = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"configure" : @YES}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (reply[@"target"]) {
            self.target = reply[@"target"];
            for (NSMutableDictionary *entry in self.queue)
                entry[@"target"] = self.target;
            self.label = reply[@"label"];
            [self updateLabel];
        } else if (!reply || reply[@"error"])
            alert(@"未更新接收者", reply[@"error"] ?: @"请运行 agentreview init");
        self.busy = NO;
        [self syncFloatingDock];
      });
    });
}

- (void)openHub:(id)sender {
    const char *port = getenv("AGENTREVIEW_PORT");
    NSString *urlStr = [NSString stringWithFormat:@"http://127.0.0.1:%s", port ? port : "7823"];
    [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:urlStr]];
}

- (void)resetSession:(id)sender {
    if (self.busy || self.sending || self.recSession)
        return;
    if (self.queue.count) {
        alert(@"请先发送待发批注", @"开启新对话前，请先处理当前队列。");
        return;
    }
    self.busy = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"reset_session" : @YES, @"target" : self.target ?: @""}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (reply[@"reset"]) {
            self.target = reply[@"target"];
            self.label = reply[@"label"];
            [self updateLabel];
            self.item.button.title = @" 新";
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1500 * NSEC_PER_MSEC),
                           dispatch_get_main_queue(), ^{
                             [self updateBadgeTitle];
                           });
        } else if (reply[@"error"]) {
            alert(@"未能重置会话", reply[@"error"]);
        }
        self.busy = NO;
      });
    });
}

- (void)submitComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
}
- (void)cancelComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
}
- (void)queueComposer:(id)sender {
    [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
}

- (void)quit:(id)sender {
    if (!self.busy && !self.sending) {
        if (self.recSession)
            [self stopRecording];
        [NSApp terminate:nil];
    }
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

- (void)pasteShot:(id)sender {
    if (self.busy || self.sending)
        return;
    self.busy = YES;
    [self.dockPanel orderOut:nil];
    [NSApp activateIgnoringOtherApps:YES];
    NSImage *img = [[NSImage alloc] initWithPasteboard:NSPasteboard.generalPasteboard];
    if (img)
        [self compose:img info:[NSMutableDictionary dictionary]];
    else
        alert(@"剪贴板没有图片", @"按 ⇧⌃⌘4 框选截图，再从菜单栏选择「从剪贴板批注」。");
    self.busy = NO;
    [self syncFloatingDock];
}

- (void)capture:(id)sender {
    if (self.busy || self.sending || self.recSession)
        return;
    self.busy = YES;
    [self.dockPanel orderOut:nil];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    NSMutableDictionary *info = contextForApp(targetApp);
    [NSApp activateIgnoringOtherApps:YES];
    if ([self ensureScreenPermission]) {
        NSRect r = [self selectRegionForApp:targetApp info:info allowHover:YES];
        if (r.size.width >= 4 && r.size.height >= 4) {
            info[@"screen_rect"] =
                @[ @(r.origin.x), @(r.origin.y), @(r.size.width), @(r.size.height) ];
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
            NSImage *img = bytes ? [[NSImage alloc] initWithData:bytes] : nil;
            if (img)
                [self compose:img info:info];
            else
                alert(@"截图失败", @"请检查屏幕录制权限，或改用剪贴板批注。");
        }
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
    if (self.busy || self.sending)
        return;
    self.busy = YES;
    [self.dockPanel orderOut:nil];
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"])
        targetApp = self.lastTargetApp;
    NSMutableDictionary *info = contextForApp(targetApp);
    [NSApp activateIgnoringOtherApps:YES];
    if ([self ensureScreenPermission]) {
        NSRect r = [self selectRegionForApp:targetApp info:info allowHover:NO];
        if (r.size.width >= 20 && r.size.height >= 20) {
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
        if (error)
            alert(@"录屏未能保存", error.localizedDescription ?: @"请重试或检查屏幕录制权限。");
        [self syncFloatingDock];
        return;
    }

    self.busy = YES;
    [self.dockPanel orderOut:nil];
    [NSApp activateIgnoringOtherApps:YES];

    info[@"video_path"] = path;
    info[@"duration_ms"] = @(MAX(500, durMs));
    NSImage *thumb = [self thumbnailForVideoAtPath:path];
    [self composeRecording:thumb durationMs:MAX(500, durMs) info:info];
    self.busy = NO;
    [self updateBadgeTitle];
    [self syncFloatingDock];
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

    CGFloat W = 456, H = thumb ? 382 : 210;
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

    NSVisualEffectView *bg = [[NSVisualEffectView alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.material = NSVisualEffectMaterialPopover;
    bg.blendingMode = NSVisualEffectBlendingModeBehindWindow;
    bg.state = NSVisualEffectStateActive;
    panel.contentView = bg;

    NSTextField *titleLabel = [NSTextField
        labelWithString:[NSString stringWithFormat:@"录屏已完成 · %@",
                                                   formatDurationSec(durMs / 1000)]];
    titleLabel.frame = NSMakeRect(20, H - 42, 240, 22);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightSemibold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];

    NSString *agentTag = linked ? (self.label.length ? self.label : @"T3") : @"手动复制";
    NSTextField *badge =
        [NSTextField labelWithString:[NSString stringWithFormat:@"  %@  ", agentTag]];
    badge.font = [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold];
    badge.textColor = linked ? NSColor.systemGreenColor : NSColor.secondaryLabelColor;
    badge.wantsLayer = YES;
    badge.layer.cornerRadius = 9;
    badge.layer.backgroundColor =
        [NSColor.quaternaryLabelColor colorWithAlphaComponent:0.18].CGColor;
    [badge sizeToFit];
    CGFloat bw = MAX(56, badge.frame.size.width + 6);
    badge.alignment = NSTextAlignmentCenter;
    badge.frame = NSMakeRect(W - bw - 20, H - 39, bw, 20);
    [bg addSubview:badge];

    NSTextField *subLabel = [NSTextField labelWithString:contextLine];
    subLabel.frame = NSMakeRect(20, H - 62, W - 40, 17);
    subLabel.font = [NSFont systemFontOfSize:11.5];
    subLabel.textColor = NSColor.secondaryLabelColor;
    subLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:subLabel];

    if (thumb) {
        NSView *previewFrame = [[NSView alloc] initWithFrame:NSMakeRect(20, 110, W - 40, 198)];
        previewFrame.wantsLayer = YES;
        previewFrame.layer.cornerRadius = 10;
        previewFrame.layer.borderWidth = 1.0;
        previewFrame.layer.borderColor =
            [NSColor.separatorColor colorWithAlphaComponent:0.5].CGColor;
        previewFrame.layer.backgroundColor =
            [NSColor.blackColor colorWithAlphaComponent:0.08].CGColor;
        previewFrame.layer.masksToBounds = YES;
        NSImageView *preview = [NSImageView imageViewWithImage:thumb];
        preview.frame = NSMakeRect(8, 8, W - 56, 182);
        preview.imageScaling = NSImageScaleProportionallyUpOrDown;
        [previewFrame addSubview:preview];
        [bg addSubview:previewFrame];
    }

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(20, 58, W - 40, 34)];
    field.bezelStyle = NSTextFieldRoundedBezel;
    field.font = [NSFont systemFontOfSize:13.5];
    field.placeholderString = @"补充一句修改说明（可选），回车直接发给 AI…";
    field.target = self;
    field.action = @selector(submitComposer:);
    [bg addSubview:field];

    NSUInteger queued = self.queue.count;
    NSString *sendTitle =
        linked
            ? (queued > 0
                   ? [NSString stringWithFormat:@"发送全部 (%lu)", (unsigned long)(queued + 1)]
                   : [NSString stringWithFormat:@"发送到 %@", self.label ?: @"T3"])
            : @"复制给 AI";

    NSButton *sendBtn = [NSButton buttonWithTitle:sendTitle
                                           target:self
                                           action:@selector(submitComposer:)];
    sendBtn.bezelStyle = NSBezelStyleRounded;
    sendBtn.keyEquivalent = @"\r";
    [sendBtn sizeToFit];
    CGFloat sw = MAX(104, sendBtn.frame.size.width + 16);
    sendBtn.frame = NSMakeRect(W - sw - 20, 15, sw, 28);
    [bg addSubview:sendBtn];

    NSButton *queueBtn = [NSButton buttonWithTitle:@"加入队列"
                                            target:self
                                            action:@selector(queueComposer:)];
    queueBtn.bezelStyle = NSBezelStyleRounded;
    [queueBtn sizeToFit];
    CGFloat qw = MAX(78, queueBtn.frame.size.width + 12);
    queueBtn.frame = NSMakeRect(W - sw - qw - 28, 15, qw, 28);
    [bg addSubview:queueBtn];

    NSButton *cancelBtn = [NSButton buttonWithTitle:@"丢弃"
                                             target:self
                                             action:@selector(cancelComposer:)];
    cancelBtn.bezelStyle = NSBezelStyleRounded;
    cancelBtn.keyEquivalent = @"\e";
    cancelBtn.frame = NSMakeRect(20, 15, 64, 28);
    [bg addSubview:cancelBtn];

    panel.initialFirstResponder = field;
    [panel center];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    NSModalResponse code = [NSApp runModalForWindow:panel];
    [panel orderOut:nil];
    if (code == NSAlertSecondButtonReturn) {
        [NSFileManager.defaultManager removeItemAtPath:info[@"video_path"] error:nil];
        return;
    }
    info[@"text"] = [field.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (code == NSAlertThirdButtonReturn) {
        [self.queue addObject:info];
        [self updateBadgeTitle];
        return;
    }
    NSMutableArray *batch = [self.queue mutableCopy];
    [batch addObject:info];
    [self.queue removeAllObjects];
    [self dispatchItems:batch];
}

- (NSRect)selectRegion {
    return [self selectRegionForApp:nil info:nil allowHover:NO];
}

- (NSRect)selectRegionForApp:(NSRunningApplication *)targetApp
                        info:(NSMutableDictionary *)info
                  allowHover:(BOOL)allowHover {
    NSScreen *screen = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    for (NSScreen *s in NSScreen.screens)
        if (NSPointInRect(NSEvent.mouseLocation, s.frame))
            screen = s;

    AXUIElementRef targetEl = NULL;
    NSRect winQuartz = NSZeroRect;
    BOOL canInspect = allowHover && targetApp && AXIsProcessTrusted();
    if (canInspect) {
        targetEl = AXUIElementCreateApplication(targetApp.processIdentifier);
        if (isWebCapableBundle(targetApp.bundleIdentifier)) {
            AXUIElementSetAttributeValue(targetEl, CFSTR("AXEnhancedUserInterface"),
                                         kCFBooleanTrue);
        }
        id win = axAttr(targetEl, kAXFocusedWindowAttribute);
        if (win)
            axRect((__bridge AXUIElementRef)win, &winQuartz);
    }

    NSPanel *panel = [[SelectionPanel alloc] initWithContentRect:screen.frame
                                                       styleMask:NSWindowStyleMaskBorderless
                                                         backing:NSBackingStoreBuffered
                                                           defer:NO];
    panel.level = NSScreenSaverWindowLevel;
    panel.collectionBehavior =
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    panel.opaque = NO;
    panel.backgroundColor = NSColor.clearColor;
    panel.acceptsMouseMovedEvents = YES;

    Shade *shade = [[Shade alloc] initWithFrame:panel.contentView.bounds];
    shade.hintText =
        canInspect ? @"悬停点选元素 · 按住拖拽自由框选 · Esc 取消"
                   : (allowHover ? @"拖拽框选要修改的区域 · Esc 取消"
                                 : @"拖拽框选要录屏的区域 · Esc 取消");
    panel.contentView = shade;
    [panel makeKeyAndOrderFront:nil];
    [NSCursor.crosshairCursor push];

    CGFloat primaryTop = NSMaxY(NSScreen.screens.firstObject.frame);
    NSPoint start = NSZeroPoint;
    NSRect result = NSZeroRect;
    NSDictionary *hovered = nil;
    CFTimeInterval lastProbe = 0;
    BOOL dragging = NO;
    BOOL movedEnough = NO;

    while (YES) {
        NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny
                                        untilDate:NSDate.distantFuture
                                           inMode:NSDefaultRunLoopMode
                                          dequeue:YES];
        if ((e.type == NSEventTypeKeyDown && e.keyCode == kVK_Escape) ||
            e.type == NSEventTypeRightMouseDown)
            break;

        if (e.type == NSEventTypeMouseMoved && !dragging && canInspect) {
            CFTimeInterval now = CFAbsoluteTimeGetCurrent();
            if (now - lastProbe >= 0.025) {
                lastProbe = now;
                NSPoint sp = NSEvent.mouseLocation;
                NSPoint qPt = NSMakePoint(sp.x, primaryTop - sp.y);
                hovered = inspectElementAt(targetEl, qPt, winQuartz);
                if (hovered) {
                    NSRect qr = [hovered[@"rect"] rectValue];
                    NSRect ar = NSMakeRect(qr.origin.x, primaryTop - NSMaxY(qr), qr.size.width,
                                           qr.size.height);
                    NSRect localR = [panel convertRectFromScreen:ar];
                    localR = NSIntersectionRect(localR, shade.bounds);
                    shade.hoverRect = localR;
                    shade.hoverLabel = hovered[@"label"];
                } else {
                    shade.hoverRect = NSZeroRect;
                    shade.hoverLabel = nil;
                }
                [shade display];
            }
        } else if (e.type == NSEventTypeLeftMouseDown) {
            start = e.locationInWindow;
            dragging = YES;
            movedEnough = NO;
            if (canInspect && !hovered) {
                NSPoint sp = [panel convertPointToScreen:start];
                hovered = inspectElementAt(targetEl, NSMakePoint(sp.x, primaryTop - sp.y),
                                           winQuartz);
            }
        } else if (dragging &&
                   (e.type == NSEventTypeLeftMouseDragged || e.type == NSEventTypeLeftMouseUp)) {
            NSPoint end = e.locationInWindow;
            end.x = MAX(0, MIN(end.x, screen.frame.size.width));
            end.y = MAX(0, MIN(end.y, screen.frame.size.height));
            CGFloat dist = hypot(end.x - start.x, end.y - start.y);
            if (dist >= 6.0)
                movedEnough = YES;

            if (movedEnough) {
                shade.hoverRect = NSZeroRect;
                shade.hoverLabel = nil;
                shade.hole = NSMakeRect(MIN(start.x, end.x), MIN(start.y, end.y),
                                        fabs(start.x - end.x), fabs(start.y - end.y));
                [shade display];
            }

            if (e.type == NSEventTypeLeftMouseUp) {
                if (movedEnough) {
                    result = region([panel convertPointToScreen:start],
                                    [panel convertPointToScreen:end], primaryTop);
                    if (info) {
                        info[@"kind"] = @"desktop_region";
                        if (!allowHover) {
                            if (screen.deviceDescription[@"NSScreenNumber"])
                                info[@"_display_id"] = screen.deviceDescription[@"NSScreenNumber"];
                            info[@"_crop_rect"] = [NSValue valueWithRect:shade.hole];
                        }
                    }
                } else if (hovered) {
                    NSRect qr = NSIntegralRect([hovered[@"rect"] rectValue]);
                    result = qr;
                    if (info) {
                        info[@"kind"] = @"desktop_element";
                        if (hovered[@"meta"])
                            info[@"element"] = hovered[@"meta"];
                        if (hovered[@"label"])
                            info[@"element_label"] = hovered[@"label"];
                        if (hovered[@"url"])
                            info[@"url"] = hovered[@"url"];
                    }
                }
                break;
            }
        } else {
            [NSApp sendEvent:e];
        }
    }

    if (targetEl)
        CFRelease(targetEl);
    [NSCursor pop];
    [panel orderOut:nil];
    return result;
}

- (void)sendQueue:(id)sender {
    if (self.sending || !self.queue.count)
        return;
    NSMutableArray *batch = [self.queue mutableCopy];
    [self.queue removeAllObjects];
    [self updateBadgeTitle];
    [self syncFloatingDock];
    [self dispatchItems:batch];
}

- (void)dispatchItems:(NSArray<NSMutableDictionary *> *)items {
    if (!items.count)
        return;
    BOOL linked = self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL;
    NSMutableDictionary *payload = [NSMutableDictionary dictionary];
    if (self.target)
        payload[@"target"] = self.target;
    if (items.count == 1 && !items[0][@"video_path"]) {
        [payload addEntriesFromDictionary:items[0]];
    } else {
        payload[@"items"] = items;
    }

    self.sending = YES;
    [self updateBadgeTitle];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:payload];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.sending = NO;
        self.busy = YES;
        [self updateBadgeTitle];
        if (reply[@"message"] && ![reply[@"delivery"] isEqual:@"sent"] &&
            ![reply[@"delivery"] isEqual:@"launched"]) {
            [NSPasteboard.generalPasteboard clearContents];
            [NSPasteboard.generalPasteboard setString:reply[@"message"]
                                              forType:NSPasteboardTypeString];
            alert(linked ? @"自动发送未确认，已复制指令" : @"已复制指令",
                  linked ? @"请检查接收端，未收到时再粘贴。" : @"粘贴到本机 AI 会话中继续。");
        } else if (!reply[@"message"]) {
            [self.queue
                insertObjects:items
                    atIndexes:[NSIndexSet indexSetWithIndexesInRange:NSMakeRange(0, items.count)]];
            [self updateBadgeTitle];
            alert(@"未能提交，已放回队列", reply[@"error"] ?: @"请检查本地服务。");
        } else {
            self.item.button.title = @" ✓";
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                           dispatch_get_main_queue(), ^{
                             [self updateBadgeTitle];
                           });
        }
        self.busy = NO;
        [self syncFloatingDock];
      });
    });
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

    CGFloat W = 456, H = 382;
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

    NSVisualEffectView *bg = [[NSVisualEffectView alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.material = NSVisualEffectMaterialPopover;
    bg.blendingMode = NSVisualEffectBlendingModeBehindWindow;
    bg.state = NSVisualEffectStateActive;
    panel.contentView = bg;

    NSTextField *titleLabel = [NSTextField labelWithString:@"这里怎么改？"];
    titleLabel.frame = NSMakeRect(20, H - 42, 220, 22);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightSemibold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];

    NSString *agentTag = linked ? (self.label.length ? self.label : @"T3") : @"手动复制";
    NSTextField *badge =
        [NSTextField labelWithString:[NSString stringWithFormat:@"  %@  ", agentTag]];
    badge.font = [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold];
    badge.textColor = linked ? NSColor.systemGreenColor : NSColor.secondaryLabelColor;
    badge.wantsLayer = YES;
    badge.layer.cornerRadius = 9;
    badge.layer.backgroundColor =
        [NSColor.quaternaryLabelColor colorWithAlphaComponent:0.18].CGColor;
    [badge sizeToFit];
    CGFloat bw = MAX(56, badge.frame.size.width + 6);
    badge.alignment = NSTextAlignmentCenter;
    badge.frame = NSMakeRect(W - bw - 20, H - 39, bw, 20);
    [bg addSubview:badge];

    NSTextField *subLabel = [NSTextField labelWithString:contextLine];
    subLabel.frame = NSMakeRect(20, H - 62, W - 40, 17);
    subLabel.font = [NSFont systemFontOfSize:11.5];
    subLabel.textColor = NSColor.secondaryLabelColor;
    subLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:subLabel];

    NSView *previewFrame = [[NSView alloc] initWithFrame:NSMakeRect(20, 110, W - 40, 198)];
    previewFrame.wantsLayer = YES;
    previewFrame.layer.cornerRadius = 10;
    previewFrame.layer.borderWidth = 1.0;
    previewFrame.layer.borderColor = [NSColor.separatorColor colorWithAlphaComponent:0.5].CGColor;
    previewFrame.layer.backgroundColor = [NSColor.blackColor colorWithAlphaComponent:0.06].CGColor;
    previewFrame.layer.masksToBounds = YES;
    NSImageView *preview = [NSImageView imageViewWithImage:img];
    preview.frame = NSMakeRect(8, 8, W - 56, 182);
    preview.imageScaling = NSImageScaleProportionallyUpOrDown;
    [previewFrame addSubview:preview];
    [bg addSubview:previewFrame];

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(20, 58, W - 40, 34)];
    field.bezelStyle = NSTextFieldRoundedBezel;
    field.font = [NSFont systemFontOfSize:13.5];
    field.stringValue = info[@"text"] ?: @"";
    field.placeholderString = @"写下修改要求，回车直发或点「加入队列」继续标下一处";
    field.target = self;
    field.action = @selector(submitComposer:);
    [bg addSubview:field];

    NSUInteger queued = self.queue.count;
    NSString *sendTitle =
        linked
            ? (queued > 0
                   ? [NSString stringWithFormat:@"发送全部 (%lu)", (unsigned long)(queued + 1)]
                   : [NSString stringWithFormat:@"发送到 %@", self.label ?: @"T3"])
            : (queued > 0
                   ? [NSString stringWithFormat:@"复制全部 (%lu)", (unsigned long)(queued + 1)]
                   : @"复制给 AI");

    NSButton *sendBtn = [NSButton buttonWithTitle:sendTitle
                                           target:self
                                           action:@selector(submitComposer:)];
    sendBtn.bezelStyle = NSBezelStyleRounded;
    sendBtn.keyEquivalent = @"\r";
    [sendBtn sizeToFit];
    CGFloat sw = MAX(104, sendBtn.frame.size.width + 16);
    sendBtn.frame = NSMakeRect(W - sw - 20, 15, sw, 28);
    [bg addSubview:sendBtn];

    NSButton *queueBtn = [NSButton buttonWithTitle:@"加入队列"
                                            target:self
                                            action:@selector(queueComposer:)];
    queueBtn.bezelStyle = NSBezelStyleRounded;
    [queueBtn sizeToFit];
    CGFloat qw = MAX(78, queueBtn.frame.size.width + 12);
    queueBtn.frame = NSMakeRect(W - sw - qw - 28, 15, qw, 28);
    [bg addSubview:queueBtn];

    NSButton *cancelBtn = [NSButton buttonWithTitle:@"取消"
                                             target:self
                                             action:@selector(cancelComposer:)];
    cancelBtn.bezelStyle = NSBezelStyleRounded;
    cancelBtn.keyEquivalent = @"\e";
    cancelBtn.frame = NSMakeRect(20, 15, 64, 28);
    [bg addSubview:cancelBtn];

    panel.initialFirstResponder = field;
    [panel center];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    while (YES) {
        NSModalResponse code = [NSApp runModalForWindow:panel];
        if (code == NSAlertSecondButtonReturn) {
            [panel orderOut:nil];
            return;
        }
        NSString *text = [field.stringValue
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (!text.length || text.length > 4000) {
            NSBeep();
            [panel makeFirstResponder:field];
            continue;
        }
        [panel orderOut:nil];
        info[@"text"] = text;
        info[@"png"] = [pngFor(img) base64EncodedStringWithOptions:0];
        if (code == NSAlertThirdButtonReturn) {
            [self.queue addObject:info];
            [self updateBadgeTitle];
            return;
        }
        NSMutableArray *batch = [self.queue mutableCopy];
        [batch addObject:info];
        [self.queue removeAllObjects];
        [self dispatchItems:batch];
        return;
    }
}

- (NSDictionary *)bridge:(NSDictionary *)info {
    NSTask *task = [NSTask new];
    task.launchPath = self.pythonPath ?: resolvePythonPath();
    task.arguments = @[ @"-I", @"-m", @"agentreview.desktop" ];
    NSPipe *inPipe = [NSPipe pipe], *outPipe = [NSPipe pipe];
    task.standardInput = inPipe;
    task.standardOutput = outPipe;
    if (![task launchAndReturnError:nil])
        return nil;
    [inPipe.fileHandleForWriting writeData:[NSJSONSerialization dataWithJSONObject:info
                                                                           options:0
                                                                             error:nil]
                                     error:nil];
    [inPipe.fileHandleForWriting closeFile];
    NSData *data = [outPipe.fileHandleForReading readDataToEndOfFile];
    return [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
}
@end

int main(int argc, const char **argv) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        __attribute__((objc_precise_lifetime)) Desk *desk = [Desk new];
        if (argc >= 2 && !strcmp(argv[1], "--check")) {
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
            printf("{\"screen\":%d,\"accessibility\":%d,\"displays\":%lu}\n",
                   CGPreflightScreenCaptureAccess(), AXIsProcessTrusted(),
                   (unsigned long)NSScreen.screens.count);
            return 0;
        }
        NSString *appSupport =
            [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/AgentReview"];
        [NSFileManager.defaultManager createDirectoryAtPath:appSupport
                                withIntermediateDirectories:YES
                                                 attributes:nil
                                                      error:nil];
        NSString *lock = [appSupport stringByAppendingPathComponent:@"desktop.lock"];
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
