#import <Carbon/Carbon.h>
#import <Cocoa/Cocoa.h>
#import <sys/file.h>

static id attribute(AXUIElementRef element, CFStringRef key) {
    CFTypeRef value = NULL;
    if (element)
        AXUIElementCopyAttributeValue(element, key, &value);
    return CFBridgingRelease(value);
}

static NSMutableDictionary *context(void) {
    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    NSMutableDictionary *info = [@{@"application" : front.localizedName ?: @""} mutableCopy];
    if (AXIsProcessTrusted() && front) {
        AXUIElementRef app = AXUIElementCreateApplication(front.processIdentifier);
        id win = attribute(app, kAXFocusedWindowAttribute);
        CFRelease(app);
        NSString *title = attribute((__bridge AXUIElementRef)win, kAXTitleAttribute);
        NSString *doc = attribute((__bridge AXUIElementRef)win, kAXDocumentAttribute);
        if (title.length)
            info[@"window"] = title;
        if ([doc hasPrefix:@"file:///"])
            doc = [NSURL URLWithString:doc].path;
        if (doc.isAbsolutePath)
            info[@"document"] = doc;
    }
    return info;
}

static NSRect region(NSPoint a, NSPoint b, CGFloat top) {
    return NSIntegralRect(
        NSMakeRect(MIN(a.x, b.x), top - MAX(a.y, b.y), fabs(a.x - b.x), fabs(a.y - b.y)));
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
@end
@implementation Shade
- (void)drawRect:(NSRect)dirty {
    [[NSColor colorWithWhite:0 alpha:0.30] setFill];
    NSRectFill(self.bounds);
    if (!NSIsEmptyRect(self.hole)) {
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
            NSFontAttributeName : [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightSemibold],
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize sz = [dim sizeWithAttributes:attrs];
        CGFloat bw = sz.width + 14;
        CGFloat bh = 22;
        CGFloat bx = MIN(MAX(8, self.hole.origin.x), self.bounds.size.width - bw - 8);
        CGFloat by = NSMaxY(self.hole) + 8;
        if (by + bh > self.bounds.size.height - 8)
            by = MAX(8, self.hole.origin.y - bh - 8);
        NSRect pill = NSMakeRect(bx, by, bw, bh);
        [[NSColor colorWithWhite:0.08 alpha:0.86] setFill];
        [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:6 yRadius:6] fill];
        [dim drawAtPoint:NSMakePoint(bx + 7, by + 4) withAttributes:attrs];
    } else {
        NSString *hint = @"拖拽框选要修改的区域  ·  Esc 或右键取消";
        NSDictionary *attrs = @{
            NSFontAttributeName : [NSFont systemFontOfSize:12.5 weight:NSFontWeightMedium],
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize sz = [hint sizeWithAttributes:attrs];
        CGFloat pw = sz.width + 26;
        CGFloat ph = 30;
        NSRect pill = NSMakeRect((self.bounds.size.width - pw) / 2.0,
                                 self.bounds.size.height - ph - 48, pw, ph);
        [[NSColor colorWithWhite:0.08 alpha:0.84] setFill];
        [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:15 yRadius:15] fill];
        [hint drawAtPoint:NSMakePoint(pill.origin.x + 13, pill.origin.y + 7) withAttributes:attrs];
    }
}
@end

@interface Desk : NSObject <NSApplicationDelegate, NSMenuDelegate>
@property(strong) NSStatusItem *item;
@property(copy) NSString *target;
@property(copy) NSString *label;
@property(copy) NSString *pythonPath;
@property(strong) NSMenuItem *settings;
@property(strong) NSMenuItem *screenPermItem;
@property(strong) NSMenuItem *accessPermItem;
@property int lockFd;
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
    dispatch_async(dispatch_get_main_queue(), ^{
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

@implementation Desk
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.pythonPath = resolvePythonPath();
    EventTypeSpec type = {kEventClassKeyboard, kEventHotKeyPressed};
    EventHotKeyRef ref;
    if (InstallApplicationEventHandler(hotKey, 1, &type, NULL, NULL) ||
        RegisterEventHotKey(kVK_ANSI_A, optionKey | shiftKey, (EventHotKeyID){'ARvw', 1},
                            GetApplicationEventTarget(), 0, &ref))
        exit(2);
    self.item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
    self.item.button.image = statusIcon();
    self.item.button.imagePosition = NSImageLeft;
    self.item.button.title = @"";
    self.item.button.toolTip = @"AgentReview · ⌥⇧A";
    NSMenu *menu = [NSMenu new];
    menu.delegate = self;
    [menu addItemWithTitle:@"框选批注    ⌥⇧A" action:@selector(capture:) keyEquivalent:@""].target = self;
    [menu addItemWithTitle:@"从剪贴板批注" action:@selector(pasteShot:) keyEquivalent:@""].target = self;
    [menu addItem:NSMenuItem.separatorItem];
    self.target = NSProcessInfo.processInfo.environment[@"AR_TARGET"];
    self.label = NSProcessInfo.processInfo.environment[@"AR_LABEL"] ?: @"自动适配";
    self.settings = [menu addItemWithTitle:@"" action:@selector(configure:) keyEquivalent:@""];
    self.settings.target = self;
    [menu addItemWithTitle:@"开启新对话" action:@selector(resetSession:) keyEquivalent:@""].target = self;
    [menu addItemWithTitle:@"打开 AgentReview 工作台…" action:@selector(openHub:) keyEquivalent:@""].target = self;
    [menu addItem:NSMenuItem.separatorItem];
    self.screenPermItem =
        [menu addItemWithTitle:@"" action:@selector(openScreenSettings:) keyEquivalent:@""];
    self.screenPermItem.target = self;
    self.accessPermItem = [menu addItemWithTitle:@"" action:@selector(access:) keyEquivalent:@""];
    self.accessPermItem.target = self;
    [menu addItem:NSMenuItem.separatorItem];
    [menu addItemWithTitle:@"重启 AgentReview" action:@selector(relaunch:) keyEquivalent:@""].target = self;
    [menu addItemWithTitle:@"退出 AgentReview" action:@selector(quit:) keyEquivalent:@""].target = self;
    [self updateLabel];
    [self refreshPermissionMenu];
    if (getenv("AR_MANUAL_ONLY"))
        self.settings.action = NULL;
    self.item.menu = menu;

    NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments;
    if (args.count >= 2 && ![args[1] hasPrefix:@"-"]) {
        NSString *pidStr = [NSString stringWithFormat:@"%d", NSProcessInfo.processInfo.processIdentifier];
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
}
- (void)menuWillOpen:(NSMenu *)menu {
    [self refreshPermissionMenu];
}
- (void)refreshPermissionMenu {
    BOOL hasScreen = CGPreflightScreenCaptureAccess();
    BOOL hasAccess = AXIsProcessTrusted();
    self.screenPermItem.title = hasScreen ? @"✓ 屏幕录制权限已开启" : @"⚠ 开启屏幕录制权限…";
    self.accessPermItem.title = hasAccess ? @"✓ 窗口与文件定位已开启" : @"授权窗口与文件定位…";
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
        t.arguments = @[
            @"-c",
            @"sleep 0.4; /usr/bin/open -n \"$1\"",
            @"_",
            bundlePath,
        ];
        [t launchAndReturnError:nil];
    }
    [NSApp terminate:nil];
}
- (void)updateLabel {
    self.settings.title = [NSString stringWithFormat:@"接收批注 · %@…", self.label];
    self.item.button.toolTip = [NSString stringWithFormat:@"AgentReview · %@ · ⌥⇧A", self.label];
}
- (void)configure:(id)sender {
    if (self.busy || self.sending || getenv("AR_MANUAL_ONLY"))
        return;
    self.busy = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"configure" : @YES}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (reply[@"target"]) {
            self.target = reply[@"target"];
            self.label = reply[@"label"];
            [self updateLabel];
        } else if (!reply || reply[@"error"])
            alert(@"未更新接收者", reply[@"error"] ?: @"请运行 agentreview init");
        self.busy = NO;
      });
    });
}
- (void)openHub:(id)sender {
    const char *port = getenv("AGENTREVIEW_PORT");
    NSString *urlStr = [NSString stringWithFormat:@"http://127.0.0.1:%s", port ? port : "7823"];
    [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:urlStr]];
}
- (void)resetSession:(id)sender {
    if (self.busy || self.sending)
        return;
    self.busy = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"reset_session" : @YES}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (reply[@"reset"]) {
            self.item.button.title = @" 新";
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1500 * NSEC_PER_MSEC),
                           dispatch_get_main_queue(), ^{
                             if (!self.sending)
                                 self.item.button.title = @"";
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
- (void)quit:(id)sender {
    if (!self.busy && !self.sending)
        [NSApp terminate:nil];
}
- (void)access:(id)sender {
    AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)
                                      @{(__bridge NSString *)kAXTrustedCheckOptionPrompt : @YES});
    openPrivacyPane(@"Privacy_Accessibility");
}
- (void)pasteShot:(id)sender {
    if (self.busy || self.sending)
        return;
    self.busy = YES;
    [NSApp activateIgnoringOtherApps:YES];
    NSImage *img = [[NSImage alloc] initWithPasteboard:NSPasteboard.generalPasteboard];
    if (img)
        [self compose:img info:[NSMutableDictionary dictionary]];
    else
        alert(@"剪贴板没有图片", @"按 ⇧⌃⌘4 框选截图，再从 AR 菜单批注。");
    self.busy = NO;
}
- (void)capture:(id)sender {
    if (self.busy || self.sending)
        return;
    self.busy = YES;
    NSMutableDictionary *info = context();
    [NSApp activateIgnoringOtherApps:YES];
    if (!CGPreflightScreenCaptureAccess()) {
        CGRequestScreenCaptureAccess();
        NSAlert *a = [NSAlert new];
        a.messageText = @"需要开启屏幕录制权限";
        a.informativeText =
            @"点击「打开系统设置」后会直接跳转到「屏幕与系统录音」，打开 AgentReview 开关后点击「已授权，立即重启」即可开始框选批注。\n\n也可以先用 ⇧⌃⌘4 截图后从菜单栏选择「从剪贴板批注」。";
        [a addButtonWithTitle:@"打开系统设置"];
        [a addButtonWithTitle:@"已授权，立即重启"];
        [a addButtonWithTitle:@"稍后"].keyEquivalent = @"\e";
        NSModalResponse res = [a runModal];
        if (res == NSAlertFirstButtonReturn) {
            openPrivacyPane(@"Privacy_ScreenCapture");
        } else if (res == NSAlertSecondButtonReturn) {
            self.busy = NO;
            [self relaunch:nil];
            return;
        }
    } else {
        NSRect r = [self selectRegion];
        if (r.size.width >= 4 && r.size.height >= 4) {
            info[@"screen_rect"] = @[ @(r.origin.x), @(r.origin.y), @(r.size.width), @(r.size.height) ];
            NSString *path = [NSTemporaryDirectory()
                stringByAppendingPathComponent:[NSUUID.UUID.UUIDString stringByAppendingString:@".png"]];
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
}
- (NSRect)selectRegion {
    NSScreen *screen = NSScreen.mainScreen;
    for (NSScreen *s in NSScreen.screens)
        if (NSPointInRect(NSEvent.mouseLocation, s.frame))
            screen = s;
    NSPanel *panel = [[SelectionPanel alloc] initWithContentRect:screen.frame
                                                       styleMask:NSWindowStyleMaskBorderless
                                                         backing:NSBackingStoreBuffered
                                                           defer:NO];
    panel.level = NSScreenSaverWindowLevel;
    panel.collectionBehavior =
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary;
    panel.opaque = NO;
    panel.backgroundColor = NSColor.clearColor;
    Shade *shade = [[Shade alloc] initWithFrame:panel.contentView.bounds];
    panel.contentView = shade;
    [panel makeKeyAndOrderFront:nil];
    [NSCursor.crosshairCursor push];
    NSPoint start = NSZeroPoint;
    NSRect result = NSZeroRect;
    BOOL dragging = NO;
    while (YES) {
        NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny
                                        untilDate:NSDate.distantFuture
                                           inMode:NSDefaultRunLoopMode
                                          dequeue:YES];
        if ((e.type == NSEventTypeKeyDown && e.keyCode == kVK_Escape) ||
            e.type == NSEventTypeRightMouseDown)
            break;
        if (e.type == NSEventTypeLeftMouseDown) {
            start = e.locationInWindow;
            dragging = YES;
        } else if (dragging &&
                   (e.type == NSEventTypeLeftMouseDragged || e.type == NSEventTypeLeftMouseUp)) {
            NSPoint end = e.locationInWindow;

            end.x = MAX(0, MIN(end.x, screen.frame.size.width));
            end.y = MAX(0, MIN(end.y, screen.frame.size.height));
            shade.hole = NSMakeRect(MIN(start.x, end.x), MIN(start.y, end.y), fabs(start.x - end.x),
                                    fabs(start.y - end.y));
            [shade display];
            if (e.type == NSEventTypeLeftMouseUp) {
                result = region([panel convertPointToScreen:start], [panel convertPointToScreen:end],
                                NSMaxY(NSScreen.screens.firstObject.frame));
                break;
            }
        } else
            [NSApp sendEvent:e];
    }
    [NSCursor pop];
    [panel orderOut:nil];
    return result;
}
- (void)compose:(NSImage *)img info:(NSMutableDictionary *)info {
    BOOL linked = self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL;
    if (self.target)
        info[@"target"] = self.target;

    NSString *appName = info[@"application"] ?: @"";
    NSString *winTitle = info[@"window"] ?: @"";
    NSString *docPath = info[@"document"] ?: @"";
    NSMutableArray *parts = [NSMutableArray array];
    if (appName.length)
        [parts addObject:appName];
    if (winTitle.length)
        [parts addObject:winTitle];
    else if (docPath.length)
        [parts addObject:docPath.lastPathComponent];
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : @"桌面选区批注";

    CGFloat W = 440, H = 376;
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
    NSTextField *badge = [NSTextField labelWithString:[NSString stringWithFormat:@"  %@  ", agentTag]];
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

    NSView *previewFrame = [[NSView alloc] initWithFrame:NSMakeRect(20, 108, W - 40, 196)];
    previewFrame.wantsLayer = YES;
    previewFrame.layer.cornerRadius = 10;
    previewFrame.layer.borderWidth = 1.0;
    previewFrame.layer.borderColor = [NSColor.separatorColor colorWithAlphaComponent:0.5].CGColor;
    previewFrame.layer.backgroundColor = [NSColor.blackColor colorWithAlphaComponent:0.06].CGColor;
    previewFrame.layer.masksToBounds = YES;
    NSImageView *preview = [NSImageView imageViewWithImage:img];
    preview.frame = NSMakeRect(8, 8, W - 56, 180);
    preview.imageScaling = NSImageScaleProportionallyUpOrDown;
    [previewFrame addSubview:preview];
    [bg addSubview:previewFrame];

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(20, 58, W - 40, 34)];
    field.bezelStyle = NSTextFieldRoundedBezel;
    field.font = [NSFont systemFontOfSize:13.5];
    field.stringValue = info[@"text"] ?: @"";
    field.placeholderString = @"写下你的修改要求，例如：把这里的标题缩短一半";
    field.target = self;
    field.action = @selector(submitComposer:);
    [bg addSubview:field];

    NSTextField *hint = [NSTextField labelWithString:@"⏎ 发送 · Esc 取消"];
    hint.frame = NSMakeRect(20, 21, 140, 16);
    hint.font = [NSFont systemFontOfSize:11];
    hint.textColor = NSColor.tertiaryLabelColor;
    [bg addSubview:hint];

    NSString *sendTitle = linked
                              ? [NSString stringWithFormat:@"发送到 %@", self.label ?: @"T3"]
                              : @"复制给 AI";
    NSButton *sendBtn = [NSButton buttonWithTitle:sendTitle
                                           target:self
                                           action:@selector(submitComposer:)];
    sendBtn.bezelStyle = NSBezelStyleRounded;
    sendBtn.keyEquivalent = @"\r";
    sendBtn.controlSize = NSControlSizeRegular;
    [sendBtn sizeToFit];
    CGFloat sw = MAX(104, sendBtn.frame.size.width + 16);
    sendBtn.frame = NSMakeRect(W - sw - 20, 15, sw, 28);
    [bg addSubview:sendBtn];

    NSButton *cancelBtn = [NSButton buttonWithTitle:@"取消"
                                             target:self
                                             action:@selector(cancelComposer:)];
    cancelBtn.bezelStyle = NSBezelStyleRounded;
    cancelBtn.keyEquivalent = @"\e";
    cancelBtn.frame = NSMakeRect(W - sw - 96, 15, 68, 28);
    [bg addSubview:cancelBtn];

    panel.initialFirstResponder = field;
    [panel center];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    while (YES) {
        NSModalResponse code = [NSApp runModalForWindow:panel];
        if (code != NSAlertFirstButtonReturn) {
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
        self.sending = YES;
        self.item.button.title = @" …";
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
          NSDictionary *reply = [self bridge:info];
          dispatch_async(dispatch_get_main_queue(), ^{
            self.sending = NO;
            self.busy = YES;
            self.item.button.title = @"";
            if (reply[@"message"] && ![reply[@"delivery"] isEqual:@"sent"] &&
                ![reply[@"delivery"] isEqual:@"launched"]) {
                [NSPasteboard.generalPasteboard clearContents];
                [NSPasteboard.generalPasteboard setString:reply[@"message"]
                                                  forType:NSPasteboardTypeString];
                alert(linked ? @"自动发送未确认，已复制指令" : @"已复制指令",
                      linked ? @"请检查接收端，未收到时再粘贴。" : @"粘贴到本机 AI 会话中继续。");
            } else if (!reply[@"message"]) {
                alert(@"未能提交，保留批注", reply[@"error"] ?: @"请检查本地服务。");
                [self compose:img info:info];
            } else {
                self.item.button.title = @" ✓";
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                               dispatch_get_main_queue(), ^{
                                 if (!self.sending)
                                     self.item.button.title = @"";
                               });
            }
            self.busy = NO;
          });
        });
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
        desk.lockFd = -1;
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
        // Carbon may register the same hotkey in multiple processes. Only one
        // destination may receive a capture, even across different T3 threads.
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
