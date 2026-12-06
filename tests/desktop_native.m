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
    NSLog(@"dock drag, refresh, clamp and reset OK");
}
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
                          [NSApp stopModalWithCode:response];
                        }];
    [[NSRunLoop mainRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
}
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        Desk *desk = [Desk new];
        dispatch_async(dispatch_get_main_queue(), ^{
          testDock(desk);
          mouse(NSEventTypeRightMouseDown, NSZeroPoint);
          if (!NSIsEmptyRect([desk selectRegion]))
              exit(4);
          mouse(NSEventTypeLeftMouseDown, NSMakePoint(250, 180));
          mouse(NSEventTypeLeftMouseDragged, NSMakePoint(150, 100));
          mouse(NSEventTypeLeftMouseUp, NSMakePoint(150, 100));
          NSRect r = [desk selectRegion];
          if (r.size.width != 100 || r.size.height != 80)
              exit(5);
          NSImage *img = [NSImage imageWithSize:NSMakeSize(250, 150)
                                        flipped:NO
                                 drawingHandler:^BOOL(NSRect rect) {
                                   [NSColor.systemBlueColor setFill];
                                   NSRectFill(rect);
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
