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

@interface Shade : NSView
@property NSRect hole;
@end
@implementation Shade
- (void)drawRect:(NSRect)dirty {
    [[NSColor colorWithWhite:0 alpha:0.28] setFill];
    NSRectFill(self.bounds);
    NSRectFillUsingOperation(self.hole, NSCompositingOperationClear);
    [NSColor.systemBlueColor setStroke];
    [NSBezierPath strokeRect:self.hole];
}
@end

@interface Desk : NSObject <NSApplicationDelegate>
@property(strong) NSStatusItem *item;
@property(copy) NSString *target;
@property(copy) NSString *label;
@property(strong) NSMenuItem *settings;
@property BOOL busy;
@property BOOL sending;
@end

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
    EventTypeSpec type = {kEventClassKeyboard, kEventHotKeyPressed};
    EventHotKeyRef ref;
    if (InstallApplicationEventHandler(hotKey, 1, &type, NULL, NULL) ||
        RegisterEventHotKey(kVK_ANSI_A, optionKey | shiftKey, (EventHotKeyID){'ARvw', 1},
                            GetApplicationEventTarget(), 0, &ref))
        exit(2);
    self.item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
    self.item.button.title = @"AR";
    self.item.button.toolTip = @"AgentReview · ⌥⇧A";
    NSMenu *menu = [NSMenu new];
    for (NSArray *pair in @[
             @[ @"框选批注    ⌥⇧A", @"capture:" ], @[ @"从剪贴板批注", @"pasteShot:" ],
             @[ @"授权文件定位…", @"access:" ], @[ @"退出 AgentReview", @"quit:" ]
         ]) {
        [menu addItemWithTitle:pair[0] action:NSSelectorFromString(pair[1]) keyEquivalent:@""].target =
            self;
    }
    self.target = NSProcessInfo.processInfo.environment[@"AR_TARGET"];
    self.label = NSProcessInfo.processInfo.environment[@"AR_LABEL"];
    self.settings = [menu insertItemWithTitle:@""
                                       action:@selector(configure:)
                                keyEquivalent:@""
                                      atIndex:2];
    self.settings.target = self;
    [self updateLabel];
    if (getenv("AR_MANUAL_ONLY"))
        self.settings.action = NULL;
    self.item.menu = menu;
    [@"ready" writeToFile:NSProcessInfo.processInfo.arguments[1]
               atomically:YES
                 encoding:NSUTF8StringEncoding
                    error:nil];
    if (getenv("AR_FIRST_RUN"))
        [self performSelector:@selector(configure:) withObject:nil afterDelay:0.2];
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
- (void)quit:(id)sender {
    if (!self.busy && !self.sending)
        [NSApp terminate:nil];
}
- (void)access:(id)sender {
    AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)
                                      @{(__bridge NSString *)kAXTrustedCheckOptionPrompt : @YES});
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
        alert(@"需要屏幕录制权限",
              @"在系统设置 → 隐私与安全性 → 屏幕与系统录音中允许 "
              @"AgentReview，然后退出并重新启动。也可以用 ⇧⌃⌘4 截图后从 AR 菜单批注。");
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
    NSAlert *a = [NSAlert new];
    a.messageText = @"这里怎么改？";
    BOOL linked = self.target ? self.target.length > 0 : getenv("T3CODE_THREAD_ID") != NULL;
    if (self.target)
        info[@"target"] = self.target;
    a.informativeText =
        [[@[ info[@"application"] ?: @"", info[@"window"] ?: @"", info[@"document"] ?: @"" ]
            componentsJoinedByString:@"\n"]
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    NSView *content = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 360, 210)];
    NSImageView *preview = [NSImageView imageViewWithImage:img];
    preview.frame = NSMakeRect(0, 44, 360, 166);
    preview.imageScaling = NSImageScaleProportionallyUpOrDown;
    [content addSubview:preview];
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 360, 30)];
    field.stringValue = info[@"text"] ?: @"";
    field.placeholderString = @"例如，把这里的标题缩短一半";
    [content addSubview:field];
    a.accessoryView = content;
    a.window.initialFirstResponder = field;
    [a.window makeFirstResponder:field];
    [a addButtonWithTitle:linked ? [NSString stringWithFormat:@"发送到 %@", self.label ?: @"T3"]
                                 : @"复制给 AI"];
    [a addButtonWithTitle:@"取消"].keyEquivalent = @"\e";
    while ([a runModal] == NSAlertFirstButtonReturn) {
        NSString *text = [field.stringValue
            stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (!text.length || text.length > 4000) {
            NSBeep();
            continue;
        }
        info[@"text"] = text;
        info[@"png"] = [pngFor(img) base64EncodedStringWithOptions:0];
        self.sending = YES;
        self.item.button.title = @"AR …";
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
          NSDictionary *reply = [self bridge:info];
          dispatch_async(dispatch_get_main_queue(), ^{
            self.sending = NO;
            self.busy = YES;
            self.item.button.title = @"AR";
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
                self.item.button.title = @"AR ✓";
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                               dispatch_get_main_queue(), ^{
                                 if (!self.sending)
                                     self.item.button.title = @"AR";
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
    task.launchPath = NSProcessInfo.processInfo.environment[@"AR_PYTHON"];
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
        if (argc != 2)
            return 1;
        if (!strcmp(argv[1], "--check")) {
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
        NSString *lock = [NSHomeDirectory()
            stringByAppendingPathComponent:@"Library/Application Support/AgentReview/desktop.lock"];
        int fd = open(lock.fileSystemRepresentation, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd < 0 || flock(fd, LOCK_EX | LOCK_NB) != 0)
            return 3;
        NSApp.delegate = desk;
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp run];
    }
    return 0;
}
