// Run via tests/desktop_native.py in an interactive Mac session.
#define main desktopMain
#import "../agentreview/Desktop.m"
#undef main

static void mouse(NSEventType type, NSPoint point) {
    [NSApp postEvent:[NSEvent mouseEventWithType:type
                                        location:point
                                   modifierFlags:0
                                       timestamp:0
                                    windowNumber:0
                                         context:nil
                                     eventNumber:1
                                      clickCount:1
                                        pressure:1]
             atStart:NO];
}
static NSEvent *dragEvent(NSWindow *window, NSEventType type, CGFloat x, CGFloat y) {
    return [NSEvent mouseEventWithType:type
                              location:NSMakePoint(x, y)
                         modifierFlags:0
                             timestamp:0
                          windowNumber:window.windowNumber
                               context:nil
                           eventNumber:1
                            clickCount:1
                              pressure:1];
}
static void testDock(Desk *desk) {
    [desk setupFloatingDock];
    [desk.queue addObject:[NSMutableDictionary dictionary]];
    [desk syncFloatingDock];
    DockGrip *grip = desk.grip;
    NSWindow *panel = desk.dockPanel;
    NSRect visible = panel.screen.visibleFrame;
    NSPoint dest = NSMakePoint(NSMidX(visible) - 120, NSMidY(visible));
    NSPoint original = panel.frame.origin;
    [grip mouseDown:dragEvent(panel, NSEventTypeLeftMouseDown, 12, 18)];
    [grip mouseDragged:dragEvent(panel, NSEventTypeLeftMouseDragged, dest.x - original.x + 12,
                                 dest.y - original.y + 18)];
    [desk syncFloatingDock];
    if (fabs(panel.frame.origin.x - dest.x) > 1)
        exit(12);
    [grip mouseUp:dragEvent(panel, NSEventTypeLeftMouseUp, 12, 18)];
    [panel setFrameOrigin:original];
    [desk syncFloatingDock];
    if (fabs(panel.frame.origin.x - dest.x) > 1 || fabs(panel.frame.origin.y - dest.y) > 1)
        exit(13);
    NSPoint limited = dockPosition(NSMakeRect(-1600, 0, 1600, 900), NSMakeSize(250, 38), -2, 3);
    if (limited.x != -1588 || limited.y != 850)
        exit(14);
    [desk resetPlacement:nil];
    if ([NSUserDefaults.standardUserDefaults objectForKey:DockPlacement])
        exit(15);
    [desk.queue removeAllObjects];
    [panel orderOut:nil];
    // Verify per-app dock blocklist, hotkey summary, bilingual helper, and secret OCR detector
    arHideDockForBundleId(@"com.test.hidden");
    if (!arIsAppDockHidden(@"com.test.hidden"))
        exit(20);
    arClearHiddenDockApps();
    if (arIsAppDockHidden(@"com.test.hidden"))
        exit(21);
    if (![arHotkeySummary(kVK_ANSI_A, optionKey | shiftKey) isEqualToString:@"⌥⇧A"])
        exit(22);
    NSImage *secretImg = [NSImage imageWithSize:NSMakeSize(520, 90)
                                        flipped:NO
                                 drawingHandler:^BOOL(NSRect rect) {
                                   [NSColor.whiteColor setFill];
                                   NSRectFill(rect);
                                   [@"API_KEY=sk-proj-1234567890abcdef123456"
                                         drawAtPoint:NSMakePoint(16, 30)
                                      withAttributes:@{
                                          NSFontAttributeName :
                                              [NSFont monospacedSystemFontOfSize:18
                                                                          weight:NSFontWeightMedium],
                                          NSForegroundColorAttributeName : NSColor.blackColor,
                                      }];
                                   return YES;
                                 }];
    NSArray<NSValue *> *secRects = arDetectSecretRects(secretImg);
    if (secRects.count < 1)
        exit(23);
    NSLog(@"dock drag, refresh, clamp, blocklist, hotkeys and secret OCR OK");
}
static Desk *gTestDesk = nil;

static void respond(NSInteger response) {
    NSTimer *timer = [NSTimer
        timerWithTimeInterval:0.2
                      repeats:NO
                        block:^(NSTimer *t) {
                          NSTextField *field = (NSTextField *)NSApp.modalWindow.initialFirstResponder;
                          if (![field isKindOfClass:NSTextField.class])
                              exit(11);
                          [NSApp.modalWindow makeFirstResponder:nil];
                          field.stringValue = @"shorten the title";
                          Desk *d = gTestDesk;
                          if (d.activeCanvas) {
                              if ([d.activeCanvas mouseDownCanMoveWindow])
                                  exit(16);
                              if (![d.activeCanvas acceptsFirstMouse:nil])
                                  exit(17);
                              NSWindow *mw = NSApp.modalWindow;
                              NSPoint winOrig = mw.frame.origin;
                              NSRect ir = [d.activeCanvas imageDrawRect];
                              NSPoint p0 = [d.activeCanvas
                                  convertPoint:NSMakePoint(ir.origin.x + ir.size.width * 0.2,
                                                           ir.origin.y + ir.size.height * 0.3)
                                        toView:nil];
                              NSPoint p1 = [d.activeCanvas
                                  convertPoint:NSMakePoint(ir.origin.x + ir.size.width * 0.7,
                                                           ir.origin.y + ir.size.height * 0.7)
                                        toView:nil];
                              d.activeCanvas.tool = ARMarkupToolPen;
                              [d.activeCanvas mouseDown:dragEvent(mw, NSEventTypeLeftMouseDown, p0.x, p0.y)];
                              [d.activeCanvas mouseDragged:dragEvent(mw, NSEventTypeLeftMouseDragged,
                                                                     (p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5)];
                              [d.activeCanvas mouseUp:dragEvent(mw, NSEventTypeLeftMouseUp, p1.x, p1.y)];
                              if (d.activeCanvas.shapes.count != 1)
                                  exit(18);
                              if (fabs(mw.frame.origin.x - winOrig.x) > 0.5 ||
                                  fabs(mw.frame.origin.y - winOrig.y) > 0.5)
                                  exit(19);
                              [d.activeCanvas clearAll];
                          }
                          if (getenv("AR_TEST_SHOTS") && response == NSAlertFirstButtonReturn) {
                              if (d.activeCanvas) {
                                  ARMarkupShape *arr = [ARMarkupShape new];
                                  arr.tool = ARMarkupToolArrow;
                                  arr.startNorm = NSMakePoint(0.18, 0.25);
                                  arr.endNorm = NSMakePoint(0.48, 0.62);
                                  [d.activeCanvas.shapes addObject:arr];
                                  ARMarkupShape *p1 = [ARMarkupShape new];
                                  p1.tool = ARMarkupToolPin;
                                  p1.startNorm = NSMakePoint(0.54, 0.66);
                                  p1.stepNumber = 1;
                                  p1.color = [NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0];
                                  [d.activeCanvas.shapes addObject:p1];
                                  ARMarkupShape *txt = [ARMarkupShape new];
                                  txt.tool = ARMarkupToolText;
                                  txt.startNorm = NSMakePoint(0.28, 0.78);
                                  txt.text = @"12px";
                                  txt.color = [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
                                  [d.activeCanvas.shapes addObject:txt];
                                  ARMarkupShape *red = [ARMarkupShape new];
                                  red.tool = ARMarkupToolRedact;
                                  red.startNorm = NSMakePoint(0.60, 0.14);
                                  red.endNorm = NSMakePoint(0.92, 0.34);
                                  [d.activeCanvas.shapes addObject:red];
                                  [d.activeCanvas setNeedsDisplay:YES];
                              }
                              NSView *v = NSApp.modalWindow.contentView;
                              [v displayIfNeeded];
                              NSBitmapImageRep *rep = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
                              [v cacheDisplayInRect:v.bounds toBitmapImageRep:rep];
                              [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                                  writeToFile:[NSString stringWithFormat:@"%s/compose.png",
                                                                         getenv("AR_TEST_SHOTS")]
                                   atomically:YES];
                          }
                          [NSApp stopModalWithCode:response];
                        }];
    [[NSRunLoop mainRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
}
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        if (getenv("AR_TEST_DARK"))
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        else
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
        Desk *desk = [Desk new];
        gTestDesk = desk;
        dispatch_async(dispatch_get_main_queue(), ^{
          testDock(desk);
          mouse(NSEventTypeRightMouseDown, NSZeroPoint);
          if (!NSIsEmptyRect([desk selectRegionForApp:nil info:nil allowHover:NO]))
              exit(4);
          mouse(NSEventTypeLeftMouseDown, NSMakePoint(250, 180));
          mouse(NSEventTypeLeftMouseDragged, NSMakePoint(150, 100));
          mouse(NSEventTypeLeftMouseUp, NSMakePoint(150, 100));
          NSRect r = [desk selectRegionForApp:nil info:nil allowHover:NO];
          if (r.size.width != 100 || r.size.height != 80)
              exit(5);
          NSImage *img = [NSImage imageWithSize:NSMakeSize(360, 200)
                                        flipped:NO
                                 drawingHandler:^BOOL(NSRect rect) {
                                   [[NSColor colorWithRed:0.96 green:0.97 blue:0.99 alpha:1] setFill];
                                   NSRectFill(rect);
                                   [[NSColor whiteColor] setFill];
                                   [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(16, 16, 328, 168)
                                                                    xRadius:12
                                                                    yRadius:12] fill];
                                   [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1] setFill];
                                   [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(32, 128, 130, 32)
                                                                    xRadius:8
                                                                    yRadius:8] fill];
                                   [[NSColor colorWithRed:0.86 green:0.88 blue:0.92 alpha:1] setFill];
                                   NSRectFill(NSMakeRect(32, 92, 260, 14));
                                   NSRectFill(NSMakeRect(32, 68, 210, 12));
                                   NSRectFill(NSMakeRect(32, 34, 180, 18));
                                   return YES;
                                 }];
          NSLog(@"selection ok");
          respond(NSAlertSecondButtonReturn);
          [desk compose:img info:[NSMutableDictionary dictionary]];
          if (desk.sending)
              exit(6);
          NSLog(@"cancel ok");
          respond(NSAlertFirstButtonReturn);
          [desk compose:img info:[@{@"application" : @"Test"} mutableCopy]];
          if (!desk.sending)
              exit(7);
          dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(),
                         ^{
                           exit(desk.sending || NSApp.modalWindow ? 8 : 0);
                         });
        });
        [NSApp run];
    }
    return 9;
}
