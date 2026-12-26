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
    if (![arRedactedText(@"Example API_KEY=sk-proj-1234567890abcdef123456") isEqual:@"Example [REDACTED]"] ||
        ![arRedactedText(@"按钮变蓝") isEqual:@"按钮变蓝"]) exit(67);
    NSView *banner=[NSView new];
    ARMarkupCanvas *canvas=[[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0,0,520,90)];
    canvas.image=secretImg;
    desk.activeCanvas=canvas;
    desk.secretBanner=banner;
    desk.detectedSecretRects=secRects;
    [desk refreshSecretCoverage];
    if (banner.hidden || !desk.pendingSecretRects.count) exit(68);
    [desk autoRedactSecrets:nil];
    if (!banner.hidden || desk.pendingSecretRects.count) exit(69);
    [canvas clearAll];
    [desk refreshSecretCoverage];
    if (banner.hidden || !desk.pendingSecretRects.count) exit(70);
    [desk dismissSecretBanner:nil];
    desk.activeCanvas=nil;
    NSLog(@"dock drag, refresh, clamp, blocklist, hotkeys, secret OCR and undo protection OK");
}
static void assertDockNoOverlap(Desk *desk, NSArray<NSView *> *views, int codeBase) {
    NSRect bounds = desk.dockPanel.contentView.bounds;
    NSMutableArray<NSView *> *visible = [NSMutableArray array];
    for (NSView *v in views) {
        if (!v || v.hidden) continue;
        if (!NSContainsRect(NSInsetRect(bounds, -0.5, -0.5), v.frame)) {
            NSLog(@"Dock view out of bounds: %@ frame=%@ bounds=%@", v, NSStringFromRect(v.frame), NSStringFromRect(bounds));
            exit(codeBase);
        }
        for (NSView *other in visible) {
            NSRect inter = NSIntersectionRect(v.frame, other.frame);
            if (inter.size.width > 0.5 && inter.size.height > 0.5) {
                NSLog(@"Dock views overlap: %@ (%@) vs %@ (%@)", v, NSStringFromRect(v.frame), other, NSStringFromRect(other.frame));
                exit(codeBase + 1);
            }
        }
        [visible addObject:v];
    }
}

static void saveDockShot(Desk *desk, NSString *filename) {
    const char *dir = getenv("AR_TEST_SHOTS");
    if (!dir || !*dir) return;
    NSView *v = desk.dockPanel.contentView;
    [v displayIfNeeded];
    NSBitmapImageRep *rep = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
    [v cacheDisplayInRect:v.bounds toBitmapImageRep:rep];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
        writeToFile:[NSString stringWithFormat:@"%s/%@", dir, filename]
         atomically:YES];
}

static void testReviewDock(Desk *desk, NSData *pngBytes) {
    NSString *savedTarget = desk.target;
    desk.target = @"daily-session";
    NSArray<NSView *> *allDockViews = @[
        desk.grip, desk.dockPickBtn, desk.dockRecBtn, desk.dockQueueBtn,
        desk.dockSendBtn, desk.dockVerifyBtn, desk.dockCloseBtn,
        desk.dockReviewTitle, desk.dockReviewAgentBtn, desk.dockRevisionBtn,
        desk.dockExitReviewBtn, desk.dockPermLabel, desk.dockPermGrantBtn
    ];
    // 1. Enter Review Context Mode (v1 + queued item + session isolation)
    NSString *rid = @"abcdef0123456789abcdef0123456789";
    [desk applyActiveReviewState:@{
        @"review_id" : rid,
        @"name" : @"Q4-Product-Roadmap-v1.pptx",
        @"kind" : @"file",
        @"version" : @1,
        @"file_policy" : @{@"disk":@1, @"auto":@NO, @"path":@"/tmp/example.pptx"},
        @"deliverable_path" : @"/tmp/Q4-Product-Roadmap-v1.pptx",
        @"target" : @"review-session-1",
        @"agent_label" : @"Codex · agentreview",
        @"linked" : @YES,
        @"revision_at" : @0,
        @"pending_verify" : @NO
    }];
    if (![[desk currentDestination] isEqualToString:@"review-session-1"]) exit(90);
    if (![[desk currentReviewId] isEqualToString:rid]) exit(91);
    if (desk.dockReviewTitle.hidden || desk.dockReviewAgentBtn.hidden || desk.dockExitReviewBtn.hidden) exit(92);

    // Queue isolation: daily item must NOT appear in review mode batch
    NSMutableDictionary *dailyItem = [@{@"text" : @"daily", @"target" : @"daily-session",
        @"png" : [pngBytes base64EncodedStringWithOptions:0]} mutableCopy];
    NSMutableDictionary *reviewItem = [@{@"text" : @"fix chart", @"target" : @"review-session-1",
        @"png" : [pngBytes base64EncodedStringWithOptions:0],
        @"review_context" : [desk currentReviewContext]} mutableCopy];
    [desk.queue addObjectsFromArray:@[dailyItem, reviewItem]];
    if ([desk matchingQueue:YES].count != 1 || [desk matchingQueue:YES].firstObject != reviewItem) exit(93);

    desk.testScreenPermOverride = 1;
    [desk layoutFloatingDock];
    if (fabs(desk.dockPanel.frame.size.height - 68.0) > 0.5) exit(94);
    if (desk.dockQueueBtn.hidden || desk.dockSendBtn.hidden) exit(95);
    assertDockNoOverlap(desk, allDockViews, 96);
    saveDockShot(desk, @"dock_review_v1.png");

    // 2. Gentle Screen Recording permission strip
    desk.testScreenPermOverride = -1;
    [desk layoutFloatingDock];
    if (fabs(desk.dockPanel.frame.size.height - 96.0) > 0.5) exit(98);
    if (desk.dockPermLabel.hidden || desk.dockPermGrantBtn.hidden) exit(99);
    assertDockNoOverlap(desk, allDockViews, 100);
    saveDockShot(desk, @"dock_review_noperm.png");
    desk.testScreenPermOverride = 1;

    // 3. Revision update v2 + Verify pill
    [desk.queue removeAllObjects];
    [desk applyActiveReviewState:@{
        @"review_id" : rid,
        @"name" : @"Q4-Product-Roadmap-v2.pptx",
        @"kind" : @"file",
        @"version" : @2,
        @"file_policy" : @{@"disk":@2, @"auto":@YES, @"path":@"/tmp/example.pptx"},
        @"deliverable_path" : @"/tmp/Q4-Product-Roadmap-v2.pptx",
        @"target" : @"review-session-1",
        @"agent_label" : @"Codex · agentreview",
        @"linked" : @YES,
        @"revision_version" : @2,
        @"revision_at" : @1700000000.0,
        @"pending_verify" : @YES,
        @"pending_verify_info" : @{
            @"id" : rid,
            @"comment_id" : @"11111111111111111111111111111111",
            @"screen_rect" : @[@10, @10, @200, @100]
        }
    }];
    if (!desk.reviewHasNewRevision || desk.dockRevisionBtn.hidden || desk.dockVerifyBtn.hidden) exit(102);
    if (fabs(desk.dockPanel.frame.size.height - 68.0) > 0.5) exit(108);
    assertDockNoOverlap(desk, allDockViews, 103);
    saveDockShot(desk, @"dock_review_v2.png");
    // Empty verification placeholders must not make the dock look actionable.
    NSDictionary *reviewWithPending=[desk.activeReview copy];
    NSMutableDictionary *emptyPending=[reviewWithPending mutableCopy];
    emptyPending[@"pending_verify_info"]=@{};
    [desk applyActiveReviewState:emptyPending];
    if (!desk.dockVerifyBtn.hidden) exit(144);
    [desk applyActiveReviewState:reviewWithPending];
    desk.verifyUnavailable=YES;
    [desk applyActiveReviewState:desk.activeReview];
    if (!desk.dockVerifyBtn.hidden) exit(142);
    NSMutableDictionary *next=[desk.activeReview mutableCopy];
    next[@"version"]=@3;
    [desk applyActiveReviewState:next];
    if (desk.dockVerifyBtn.hidden) exit(143);
    desk.testScreenPermOverride = 0;

    // 4. Exit review mode restores normal 38pt dock & original daily destination
    [desk exitReviewMode:nil];
    if (desk.activeReview != nil || !desk.dockReviewTitle.hidden || !desk.dockRevisionBtn.hidden) exit(105);
    if (fabs(desk.dockPanel.frame.size.height - 38.0) > 0.5) exit(106);
    if (![[desk currentDestination] isEqualToString:@"daily-session"]) exit(107);
    desk.target = savedTarget;
    NSLog(@"Floating dock Review Context Mode, permission guidance, v2 update and exit OK");
}

@interface SelectionDesk : Desk
@property NSRect captured;
@property(copy) NSDictionary *selected;
@end
@implementation SelectionDesk
- (NSRunningApplication *)liveTarget { return NSRunningApplication.currentApplication; }
- (void)captureLiveRegionAndShowQuickPopover:(NSRect)rect element:(NSDictionary *)item {
    self.captured=rect;
    self.selected=item;
}
@end

static NSDictionary *candidate(NSRect rect,NSString *role) {
    return @{@"rect":[NSValue valueWithRect:rect],@"meta":@{@"role":role}};
}

static void testSelectionPriority(void) {
    NSRect viewport=NSMakeRect(0,0,1024,768);
    NSDictionary *first=candidate(NSMakeRect(100,100,110,18),@"SlideText");
    NSDictionary *second=candidate(NSMakeRect(100,119,240,18),@"SlideText");
    NSPoint point=NSMakePoint(155,120);
    NSArray *lines=arLiveCandidates(nil,@[first,second],point,viewport,YES);
    if (![lines isEqual:@[second]]) {
        NSLog(@"Pointer inside second line must not pick the shorter first line: %@",lines);
        exit(130);
    }
    // A bare diagram near a word, a canvas with a button, and an accessible
    // group containing smaller drawn text need three different selections.
    NSDictionary *text=candidate(NSMakeRect(100,109,90,18),@"SlideText");
    NSDictionary *button=candidate(NSMakeRect(80,100,175,40),@"AXButton");
    NSDictionary *group=candidate(NSMakeRect(80,100,175,40),@"AXGroup");
    NSDictionary *icon=candidate(NSMakeRect(191,106,26,26),@"SlideShape");
    if (![arLiveCandidates(nil,@[text,icon],NSMakePoint(189,119),viewport,YES) isEqual:@[text]]) exit(131);
    if (![arLiveCandidates(@[button],@[text],point,viewport,YES).firstObject isEqual:button]) exit(132);
    if (![arLiveCandidates(@[group],@[text],point,viewport,NO) isEqual:@[text,group]]) exit(133);
    // Identical OCR and AX geometry is a single Tab stop. Keep the source metadata.
    NSDictionary *ax=candidate(NSMakeRect(100,109,90,18),@"AXStaticText");
    if (![arLiveCandidates(@[ax,group],@[text],point,viewport,YES) isEqual:@[ax,group]]) exit(134);
    // Two overlapping padded lines at a baseline must follow the nearer center.
    NSDictionary *a=candidate(NSMakeRect(100,100,90,22),@"SlideText");
    NSDictionary *b=candidate(NSMakeRect(100,118,215,22),@"SlideText");
    if (![arLiveCandidates(nil,@[a,b],NSMakePoint(150,121),viewport,NO) isEqual:@[b]]) exit(135);
    // Text partly outside the window must not become invisible context.
    NSDictionary *partial=@{@"rect":[NSValue valueWithRect:NSMakeRect(-20,20,120,26)],@"text":@"outside",@"meta":@{@"role":@"SlideText"}};
    NSDictionary *visible=arLiveCandidates(nil,@[partial],NSMakePoint(4,23),viewport,YES).firstObject;
    if (!visible || visible[@"meta"] || visible[@"text"] || NSMinX([visible[@"rect"] rectValue])<0) exit(136);
    // A full document background should be reachable through Tab, but a blank
    // part of a page is not an invitation to capture the entire document.
    NSDictionary *page=candidate(NSMakeRect(70,70,840,620),@"VisualRegion");
    if (arLiveCandidates(nil,@[page,text],NSMakePoint(537,312),viewport,YES).count ||
        ![arLiveCandidates(nil,@[page,text],point,viewport,YES) isEqual:@[text,page]]) exit(139);
    // A font change can split one visually continuous line. The same geometry
    // with a real column gutter must stay separate.
    NSArray *mixed=@[candidate(NSMakeRect(60,100,165,23),@"SlideText"),
                     candidate(NSMakeRect(247,100,150,22),@"SlideText")];
    NSArray *runs=arReconcileText(mixed,@[[NSValue valueWithRect:NSMakeRect(61,103,333,17)]]);
    if (runs.count!=1 || NSWidth([runs[0][@"rect"] rectValue])<330) exit(140);
    runs=arReconcileText(mixed,@[[NSValue valueWithRect:NSMakeRect(63,103,159,17)],
                                 [NSValue valueWithRect:NSMakeRect(250,103,144,16)]]);
    if (runs.count!=2) exit(141);
    // The same sentence can also have several ink runs split by wide word spaces.
    runs=arReconcileText(mixed,@[[NSValue valueWithRect:NSMakeRect(63,103,165,17)],
                                 [NSValue valueWithRect:NSMakeRect(240,103,154,16)]]);
    if (runs.count!=1 || NSWidth([runs[0][@"rect"] rectValue])<330) exit(142);
    NSLog(@"Dense lines, adjacent contours, clickable AX controls, nested text and cropped metadata OK");
}

static void testDenseShapes(void) {
        NSRect screen=NSMakeRect(-800,0,800,600);
        NSRect view=NSMakeRect(-800,300,800,600);
        NSImage *img=[NSImage imageWithSize:screen.size flipped:NO drawingHandler:^BOOL(NSRect rect) {
            [[NSColor colorWithRed:.07 green:.1 blue:.18 alpha:1] setFill]; NSRectFill(rect);
            for (int n=0;n<30;n++) {
                CGFloat height=40+7*(n%9);
                NSRect bar=NSMakeRect(30+24*n,350,15,height);
                [[NSColor colorWithRed:.09 green:.78 blue:.67 alpha:1] setFill];
                [[NSBezierPath bezierPathWithRoundedRect:bar xRadius:3 yRadius:3] fill];
            }
            for (int i=0;i<8;i++) {
                [NSColor.whiteColor setFill]; NSRectFill(NSMakeRect(30+91*i,130,89,35));
                [@"测试" drawAtPoint:NSMakePoint(41+91*i,138) withAttributes:@{
                    NSFontAttributeName:[NSFont systemFontOfSize:16],NSForegroundColorAttributeName:NSColor.blackColor}];
            }
            return YES;
        }];
        CGImageRef cg=[img CGImageForProposedRect:NULL context:nil hints:nil];
        NSArray *visual=arBuildVisualElements(cg,screen,900,view,YES);
        int correct=0, cells=0;
        for(int n=0;n<30;n++) {
            CGFloat height=40+7*(n%9);
            NSPoint p=NSMakePoint(-763+24*n,550-height/2);
            NSArray *chain=arLiveCandidates(nil,visual,p,view,YES);
            NSRect r=[chain.firstObject[@"rect"] rectValue];
            if (fabs(NSWidth(r)-15)<4 && fabs(NSHeight(r)-height)<5) correct++;
        }
        for(int i=0;i<8;i++) {
            NSArray *chain=arLiveCandidates(nil,visual,NSMakePoint(-695+i*91,750),view,YES);
            for (NSDictionary *node in chain) {
                NSRect r=[node[@"rect"] rectValue];
                if (fabs(NSWidth(r)-89)<5 && fabs(NSHeight(r)-35)<4) {cells++;break;}
            }
        }
        if (correct!=30 || cells!=8) exit(137);
        for (NSDictionary *box in visual) {
            if (box[@"text"] || box[@"meta"][@"text"]) exit(138);
        }
        NSLog(@"Non-primary display: all 30 thin bars and 8 table cells hit, no OCR stored in hover map");
}

static void testLiveElements(void) {
    testDenseShapes();
    testSelectionPriority();
    SelectionDesk *desk=[SelectionDesk new];
    desk.continuousAnnotating=YES;
    desk.livePID=getpid();
    NSRect frame=NSMakeRect(0,0,640,360);
    CGFloat top=NSMaxY(NSScreen.screens.firstObject.frame);
    NSWindow *window=[[NSWindow alloc] initWithContentRect:NSMakeRect(0,top-360,640,360)
        styleMask:NSWindowStyleMaskBorderless backing:NSBackingStoreBuffered defer:NO];
    ARLiveOverlayView *overlay=[[ARLiveOverlayView alloc] initWithFrame:frame];
    window.contentView=overlay;
    desk.liveOverlayViews=[@[overlay] mutableCopy];
    desk.liveWindow=frame;
    NSPoint point=NSMakePoint(160,145);
    NSDictionary *reader=@{(id)kCGWindowOwnerPID:@123456,(id)kCGWindowBounds:CFBridgingRelease(CGRectCreateDictionaryRepresentation(frame))};
    if (!NSEqualRects(arLiveWindowAt(@[reader],123456,point),frame) ||
        !NSIsEmptyRect(arLiveWindowAt(@[reader],654321,point))) exit(129);
    NSDictionary *leaf=@{@"rect":[NSValue valueWithRect:NSMakeRect(100,120,165,44)],@"meta":@{@"role":@"AXButton"}};
    NSDictionary *parent=@{@"rect":[NSValue valueWithRect:NSMakeRect(70,100,425,172)],@"meta":@{@"role":@"AXGroup"}};
    desk.liveCandidates=arLiveCandidates(@[leaf,parent],nil,point,frame,NO);
    [desk paintLiveSelection];
    if (!NSEqualRects(overlay.hoverRect,NSMakeRect(100,196,165,44)) || ![overlay.hoverLabel containsString:@"1/2"]) exit(120);
    CGEventRef tab=CGEventCreateKeyboardEvent(NULL,kVK_Tab,true);
    CGEventSetFlags(tab,0);
    if ([desk handleLiveTapEvent:tab type:kCGEventKeyDown] || desk.liveDepth!=1 || NSWidth(overlay.hoverRect)!=425) exit(121);
    CGEventSetFlags(tab,kCGEventFlagMaskShift);
    if ([desk handleLiveTapEvent:tab type:kCGEventKeyDown] || desk.liveDepth!=0) exit(122);
    CFRelease(tab);
    CGEventRef click=CGEventCreateMouseEvent(NULL,kCGEventLeftMouseDown,point,kCGMouseButtonLeft);
    CGEventSetFlags(click,0);
    [desk handleLiveTapEvent:click type:kCGEventLeftMouseDown];
    [desk handleLiveTapEvent:click type:kCGEventLeftMouseUp];
    if (![desk.selected isEqual:leaf] || !NSEqualRects(desk.captured,[leaf[@"rect"] rectValue])) exit(123);
    [desk handleLiveTapEvent:click type:kCGEventLeftMouseDown];
    CGEventSetLocation(click,CGPointMake(260,225));
    [desk handleLiveTapEvent:click type:kCGEventLeftMouseUp];
    if (desk.selected || !NSEqualRects(desk.captured,NSMakeRect(160,145,100,80))) exit(124);
    CGEventSetFlags(click,kCGEventFlagMaskCommand);
    if ([desk handleLiveTapEvent:click type:kCGEventLeftMouseDown]!=click || desk.liveDragging) exit(125);
    // Clicking outside the active window (e.g. second window or second display) must pass through cleanly!
    CGEventSetFlags(click,0);
    CGEventSetLocation(click,CGPointMake(760,145));
    if ([desk handleLiveTapEvent:click type:kCGEventLeftMouseDown]!=click || desk.liveDragging) exit(139);
    CFRelease(click);
    CGEventRef scroll=CGEventCreateScrollWheelEvent(NULL,kCGScrollEventUnitPixel,1,10);
    NSUInteger epoch=desk.liveEpoch;
    if ([desk handleLiveTapEvent:scroll type:kCGEventScrollWheel]!=scroll || !NSIsEmptyRect(overlay.hoverRect) ||
        desk.liveCandidates || desk.liveEpoch==epoch) exit(126);
    CFRelease(scroll);
    // Actual on-device Vision on a synthetic page. No access to real display contents.
    NSImage *page=[NSImage imageWithSize:frame.size flipped:NO drawingHandler:^BOOL(NSRect r){
        [NSColor.whiteColor setFill]; NSRectFill(r);
        [@"Review invoice details" drawAtPoint:NSMakePoint(100,189) withAttributes:@{
            NSFontAttributeName:[NSFont systemFontOfSize:32],NSForegroundColorAttributeName:NSColor.blackColor}];
        return YES;
    }];
    CGImageRef cg=[page CGImageForProposedRect:NULL context:nil hints:nil];
    NSArray *visual=arBuildVisualElements(cg,window.frame,top,frame,YES);
    desk.liveCandidates=arLiveCandidates(@[parent],visual,point,frame,YES);
    if (![desk.liveCandidates.firstObject[@"is_visual"] boolValue]) { NSLog(@"Vision hits %@",visual); exit(127); }
    [desk paintLiveSelection];
    if (NSIsEmptyRect(overlay.hoverRect)) exit(128);
    if (getenv("AR_TEST_SHOTS")) {
        [page lockFocus];
        [overlay drawRect:frame];
        [page unlockFocus];
        NSBitmapImageRep *rep=[[NSBitmapImageRep alloc] initWithData:page.TIFFRepresentation];
        [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
            writeToFile:[NSString stringWithFormat:@"%s/live_selection.png",getenv("AR_TEST_SHOTS")] atomically:YES];
    }
    NSLog(@"Live AX hover, Tab, click, drag, scroll, passthrough and Vision page hits OK");
}

static void testLiveCaptureAndQuickPopover(Desk *desk, NSImage *img) {
    NSString *savedTarget = desk.target;
    desk.target = @"";
    [desk showQuickNotePopoverForImage:img info:[NSMutableDictionary dictionary] quartzRect:NSMakeRect(140,140,240,120)];
    BOOL copyAction=NO;
    for (NSView *view in desk.quickNotePanel.contentView.subviews) {
        if ([view isKindOfClass:NSButton.class] && [(NSButton *)view action]==@selector(quickNoteSendNow:))
            copyAction=[[(NSButton *)view title] isEqual:L(@"复制",@"Copy")];
    }
    if (!copyAction) exit(183);
    [desk dismissQuickNotePopover];
    desk.target = @"live-session";
    // 1. Inline Quick-Note Popover: show beside box, snapshot, type note, queue & continue
    NSMutableDictionary *info = [@{
        @"application" : @"Preview",
        @"native_page_text" : @"第 3 页，共 9 页",
        @"screen_rect" : @[@140, @140, @240, @120]
    } mutableCopy];
    [desk showQuickNotePopoverForImage:img info:info quartzRect:NSMakeRect(140, 140, 240, 120)];
    if (!desk.quickNotePanel || !desk.quickNotePanel.isVisible || !desk.quickNoteField) exit(110);
    const char *shotDir = getenv("AR_TEST_SHOTS");
    if (shotDir && *shotDir) {
        NSView *qv = desk.quickNotePanel.contentView;
        [qv displayIfNeeded];
        NSBitmapImageRep *qrep = [qv bitmapImageRepForCachingDisplayInRect:qv.bounds];
        [qv cacheDisplayInRect:qv.bounds toBitmapImageRep:qrep];
        [[qrep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
            writeToFile:[NSString stringWithFormat:@"%s/quick_popover.png", shotDir]
             atomically:YES];
    }
    // Empty note guard must keep popover open and NOT queue an empty item
    NSUInteger beforeQ = desk.queue.count;
    desk.quickNoteField.stringValue = @"   ";
    [desk quickNoteQueueAndContinue:nil];
    if (!desk.quickNotePanel || desk.queue.count != beforeQ) exit(115);

    // Inline 1-click secret redaction directly inside Quick-Note Popover
    desk.quickNoteSecretRects = @[[NSValue valueWithRect:NSMakeRect(0.18, 0.22, 0.45, 0.16)]];
    desk.quickNoteSecretBadge.stringValue = arUseEnglish()
        ? [NSString stringWithFormat:@"⚠ %@", arPlural(1, @"possible secret", @"possible secrets")]
        : @"⚠ 发现 1 处疑似密钥";
    desk.quickNoteSecretBadge.hidden = NO;
    desk.quickNoteRedactBtn.hidden = NO;
    [desk updateQuickNoteSecretLayoutAnimated:NO];
    if (shotDir && *shotDir) {
        NSView *qv = desk.quickNotePanel.contentView;
        [qv displayIfNeeded];
        NSBitmapImageRep *qrep = [qv bitmapImageRepForCachingDisplayInRect:qv.bounds];
        [qv cacheDisplayInRect:qv.bounds toBitmapImageRep:qrep];
        [[qrep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
            writeToFile:[NSString stringWithFormat:@"%s/quick_popover_secret.png", shotDir]
             atomically:YES];
    }
    [desk quickNoteRedactSecrets:nil];
    if ([desk.quickNoteInfo[@"masks"] count] != 1 || !desk.quickNoteRedactBtn.hidden ||
        desk.quickNoteSecretBadge.hidden) exit(116);

    desk.quickNoteField.stringValue = @"图 2 字体调大一点";
    [desk quickNoteQueueAndContinue:nil];
    if (desk.quickNotePanel != nil || desk.queue.count != beforeQ + 1) exit(111);
    [desk.queue removeLastObject];
    [desk saveQueueToDisk];

    // 2. Passthrough Resizable Recording Region Frame (ignoresMouseEvents == YES on frame!)
    desk.recPrepAppRect = NSMakeRect(200, 200, 420, 260);
    desk.recPrepActive = YES;
    [desk buildRecordingPrepChrome];
    [desk updateRecordingPrepLayout];
    if (!desk.recPrepFrameWindow || !desk.recPrepFrameWindow.ignoresMouseEvents) exit(112);
    if (desk.recPrepHandles.count != 4 || !desk.recPrepBar || !desk.recPrepMoveStrip || !desk.recPrepDimLabel) exit(113);
    if (![desk.recPrepDimLabel.stringValue isEqualToString:@"420 × 260"]) exit(117);
    if (shotDir && *shotDir) {
        NSView *bv = desk.recPrepBar.contentView;
        [bv displayIfNeeded];
        NSBitmapImageRep *brep = [bv bitmapImageRepForCachingDisplayInRect:bv.bounds];
        [bv cacheDisplayInRect:bv.bounds toBitmapImageRep:brep];
        [[brep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
            writeToFile:[NSString stringWithFormat:@"%s/rec_prep_bar.png", shotDir]
             atomically:YES];
    }
    // Dragging the move strip repositions the frame and clamps safely inside the display
    ARRecordHandleView *mv = (ARRecordHandleView *)desk.recPrepMoveStrip.contentView;
    if (mv.handleKind != 0 || !mv.onDrag) exit(118);
    NSRect origR = desk.recPrepAppRect;
    mv.onDrag(NSMakePoint(35.0, -25.0));
    if (fabs(desk.recPrepAppRect.origin.x - (origR.origin.x + 35.0)) > 1.0 ||
        fabs(desk.recPrepAppRect.origin.y - (origR.origin.y - 25.0)) > 1.0) exit(119);
    // Extreme drag must stay clamped inside visible display frame
    mv.onDrag(NSMakePoint(99999.0, 99999.0));
    NSScreen *sc0 = NSScreen.screens.firstObject;
    if (sc0 && NSMaxX(desk.recPrepAppRect) > NSMaxX(sc0.visibleFrame) + 2000.0) exit(140);
    [desk cancelRecordingPrep:nil];
    if (desk.recPrepActive || desk.recPrepFrameWindow != nil || desk.recPrepBar != nil ||
        desk.recPrepMoveStrip != nil || desk.recPrepKeyMonitor != nil) exit(114);
    desk.target = savedTarget;
    NSLog(@"Inline quick-note popover, inline redaction & passthrough recording frame OK");
}

static Desk *gTestDesk = nil;

static void respond(NSInteger response) {
    // A send while Vision is still scanning is intentionally rejected. Wait for
    // the real result even on a cold CI machine. Cancellation must work at once.
    NSTimeInterval deadline = NSProcessInfo.processInfo.systemUptime + 12;
    NSTimer *timer = [NSTimer
        timerWithTimeInterval:0.2
                      repeats:YES
                        block:^(NSTimer *t) {
                          Desk *d = gTestDesk;
                          if (response == NSAlertFirstButtonReturn) {
                              if (d.scanningSecrets || d.binding) {
                                  if (NSProcessInfo.processInfo.systemUptime < deadline) return;
                                  NSLog(@"Compose still waiting for scan (%d) or binding (%d)", d.scanningSecrets, d.binding);
                                  exit(171);
                              }
                              if (!d.secretBanner.hidden || d.pendingSecretRects.count) {
                                  NSLog(@"Unexpected warning on synthetic image: %@", d.secretLabel.stringValue);
                                  exit(172);
                              }
                          }
                          [t invalidate];
                          NSTextField *field = (NSTextField *)NSApp.modalWindow.initialFirstResponder;
                          if (![field isKindOfClass:NSTextField.class])
                              exit(11);
                          [NSApp.modalWindow makeFirstResponder:nil];
                          field.stringValue = @"shorten the title";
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
                              // Verify zoom in/out/reset, anchor-preserving zoom, panning, fine zoomed markup,
                              // zoom-invariant export, and Compose expand/restore layout.
                              NSData *pngAt1x = pngFor([d.activeCanvas renderedImage]);
                              NSRect fitRect = [d.activeCanvas fitImageRect];
                              [d markupZoomIn:nil];
                              if (d.activeCanvas.zoomScale <= 1.05 ||
                                  ![d.composeZoomResetBtn.title isEqualToString:@"125%"])
                                  exit(180);
                              // Anchor-preserving zoom to 400% around a non-center point
                              NSPoint anchor = NSMakePoint(NSMidX(fitRect) + fitRect.size.width * 0.25,
                                                           NSMidY(fitRect) - fitRect.size.height * 0.2);
                              NSPoint normBefore = [d.activeCanvas normFromViewPoint:anchor];
                              [d.activeCanvas setZoomScale:4.0 aroundViewPoint:anchor];
                              NSPoint normAfter = [d.activeCanvas normFromViewPoint:anchor];
                              if (fabs(normBefore.x - normAfter.x) > 0.02 ||
                                  fabs(normBefore.y - normAfter.y) > 0.02)
                                  exit(181);
                              if (![d.composeZoomResetBtn.title isEqualToString:@"400%"] ||
                                  ![d.activeCanvas canPan])
                                  exit(182);
                              // Zoomed export must be byte-identical to 1x export
                              NSData *pngAt4x = pngFor([d.activeCanvas renderedImage]);
                              if (![pngAt1x isEqualToData:pngAt4x])
                                  exit(183);
                              // Drag-to-pan in View tool moves panOffset without drawing or moving window
                              d.activeCanvas.tool = ARMarkupToolNone;
                              NSPoint panBefore = d.activeCanvas.panOffset;
                              NSPoint c0 = [d.activeCanvas convertPoint:NSMakePoint(NSMidX(d.activeCanvas.bounds),
                                                                                    NSMidY(d.activeCanvas.bounds))
                                                                 toView:nil];
                              [d.activeCanvas mouseDown:dragEvent(mw, NSEventTypeLeftMouseDown, c0.x, c0.y)];
                              [d.activeCanvas mouseDragged:dragEvent(mw, NSEventTypeLeftMouseDragged, c0.x + 28, c0.y - 18)];
                              [d.activeCanvas mouseUp:dragEvent(mw, NSEventTypeLeftMouseUp, c0.x + 28, c0.y - 18)];
                              if (fabs(d.activeCanvas.panOffset.x - panBefore.x) < 1.0 &&
                                  fabs(d.activeCanvas.panOffset.y - panBefore.y) < 1.0)
                                  exit(184);
                              if (d.activeCanvas.shapes.count != 1)
                                  exit(185);
                              // Fine-grained small box while zoomed at 400% (norm delta < 0.015, view delta > 5pt)
                              d.activeCanvas.tool = ARMarkupToolRect;
                              [d.activeCanvas mouseDown:dragEvent(mw, NSEventTypeLeftMouseDown, c0.x, c0.y)];
                              [d.activeCanvas mouseDragged:dragEvent(mw, NSEventTypeLeftMouseDragged, c0.x + 8, c0.y + 8)];
                              [d.activeCanvas mouseUp:dragEvent(mw, NSEventTypeLeftMouseUp, c0.x + 8, c0.y + 8)];
                              if (d.activeCanvas.shapes.count != 2)
                                  exit(186);
                              // Zoom out below 100% and reset to 100%
                              [d markupZoomReset:nil];
                              if (fabs(d.activeCanvas.zoomScale - 1.0) > 0.001 ||
                                  d.activeCanvas.panOffset.x != 0 || d.activeCanvas.panOffset.y != 0)
                                  exit(187);
                              [d markupZoomOut:nil];
                              if (d.activeCanvas.zoomScale >= 0.99 ||
                                  ![d.composeZoomResetBtn.title isEqualToString:@"75%"])
                                  exit(188);
                              [d markupZoomReset:nil];
                              // Expand & restore Compose window, verify canvas grows and zoomHud never overlaps sBanner
                              NSRect normalCanvas = d.activeCanvas.frame;
                              [d toggleComposeExpand:nil];
                              if (!d.composeExpanded || d.activeCanvas.frame.size.height <= normalCanvas.size.height + 10)
                                  exit(189);
                              if (NSIntersectsRect(d.composeZoomHud.frame, d.secretBanner.frame))
                                  exit(190);
                              [d toggleComposeExpand:nil];
                              if (d.composeExpanded ||
                                  fabs(d.activeCanvas.frame.size.height - normalCanvas.size.height) > 2.0)
                                  exit(191);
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
static NSView *findView(NSView *view, Class cls) {
    if ([view isKindOfClass:cls]) return view;
    for (NSView *child in view.subviews) {
        NSView *match = findView(child, cls);
        if (match) return match;
    }
    return nil;
}
static NSButton *evidenceButton(NSView *view, NSInteger tag) {
    if ([view isKindOfClass:NSButton.class] && view.tag==tag &&
        ((NSButton *)view).action==@selector(finishEvidence:)) return (NSButton *)view;
    for (NSView *sub in view.subviews) {
        NSButton *button=evidenceButton(sub,tag);
        if (button) return button;
    }
    return nil;
}

static void testEvidence(Desk *desk,NSData *png) {
    desk.target=@"QA-A";
    desk.label=@"Codex · Checkout redesign";
    BOOL en=getenv("AR_TEST_EN")!=NULL;
    NSMutableDictionary *first=[@{@"target":desk.target,@"text":en?@"Use a lighter blue for the primary button.":@"主按钮改成浅蓝色，左右各增加 8 像素。",
        @"application":@"Design Preview",@"window":@"Checkout",@"url":@"https://demo.local/checkout?ignore=secret",
        @"element":@{@"role":@"AXButton",@"title":en?@"Continue":@"继续"},@"ocr_text":@"Continue",
        @"screen_rect":@[@212,@97,@540,@360],@"size_pt":@[@540,@360],@"scale":@2,
        @"appearance":@"light",@"bundle_id":@"local.example.desktop",@"safe_queue":@YES,@"png":png} mutableCopy];
    NSMutableDictionary *second=[@{@"target":desk.target,@"text":@"Move the label up",@"minimal":@YES,
        @"safe_queue":@YES,@"png":png} mutableCopy];
    NSMutableDictionary *elsewhere=[@{@"target":@"QA-B",@"text":@"Not in this batch",@"safe_queue":@YES,@"png":png} mutableCopy];
    [desk.queue addObjectsFromArray:@[first,elsewhere,second]];
    if (![desk saveQueueToDisk]) exit(100);
    __block NSInteger step=0;
    NSTimer *timer=[NSTimer timerWithTimeInterval:.08 repeats:YES block:^(NSTimer *t) {
        NSView *root=NSApp.modalWindow.contentView;
        NSButton *next=evidenceButton(root,41);
        if (!next) return;
        NSButton *prev=evidenceButton(root,40);
        if (step==0) {
            if (!next.enabled || prev.enabled || ![first[@"evidence_reviewed"] boolValue] ||
                ![second[@"evidence_reviewed"] boolValue] || elsewhere[@"evidence_reviewed"]) exit(101);
            NSString *url=first[@"approved_context"][@"fields"][@"url"];
            if (![url isEqual:@"https://demo.local/checkout"]) exit(102);
            if (getenv("AR_TEST_SHOTS")) {
                [root displayIfNeeded];
                NSBitmapImageRep *rep=[root bitmapImageRepForCachingDisplayInRect:root.bounds];
                [root cacheDisplayInRect:root.bounds toBitmapImageRep:rep];
                [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                    writeToFile:[NSString stringWithFormat:@"%s/evidence.png",getenv("AR_TEST_SHOTS")] atomically:YES];
            }
            step++;
            [next performClick:nil];
        } else if (step==1) {
            if (!prev.enabled || next.enabled) exit(103);
            step++;
            [prev performClick:nil];
        } else if (step==2) {
            if (prev.enabled || !next.enabled) exit(104);
            step++;
            [evidenceButton(root,NSModalResponseCancel) performClick:nil];
        } else {
            step++;
            [evidenceButton(root,42) performClick:nil];
        }
    }];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSModalPanelRunLoopMode];
    [desk previewQueuedEvidence:nil];
    if (step!=3 || !first[@"approved_context"] || first[@"minimal"]) exit(105);
    NSString *index=[NSString stringWithContentsOfFile:queueStorePath() encoding:NSUTF8StringEncoding error:nil];
    if (![index containsString:@"evidence_reviewed"] || [index containsString:@"approved_context"] ||
        [index containsString:@"secret"] || [index containsString:@"AXButton"] || [index containsString:@"Continue"]) exit(106);
    [desk previewQueuedEvidence:nil];
    [timer invalidate];
    if (step!=4 || ![first[@"minimal"] boolValue] || first[@"approved_context"] || first[@"url"] ||
        first[@"ocr_text"] || first[@"element"] || elsewhere[@"minimal"] || desk.sending) exit(107);
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count!=3 || ![desk.queue.firstObject[@"evidence_reviewed"] boolValue] ||
        desk.queue.firstObject[@"approved_context"]) exit(108);
    if (![desk discardQueueEntries:[desk.queue copy]]) exit(109);
    NSLog(@"Preview metadata, recipient scope, navigation, minimize and restart OK");
}

static void testStartupReceipts(Desk *desk,NSData *png) {
    if (!getenv("AGENTREVIEW_T3") || ![[NSProcessInfo.processInfo.environment objectForKey:@"T3CODE_THREAD_ID"] isEqual:@"test"]) exit(71);
    NSString *key=NSUUID.UUID.UUIDString;
    NSMutableDictionary *entry=[@{@"request_id":key,@"target":@"test",@"safe_queue":@YES,@"minimal":@YES,
        @"text":@"recover receipt",@"png":png} mutableCopy];
    [desk.queue addObject:entry];
    if (![desk saveQueueToDisk]) exit(72);
    NSDictionary *request=[desk receiptBatches:desk.queue].firstObject;
    NSDictionary *reply=[desk bridge:request];
    if (![reply[@"delivery"] isEqual:@"sent"]) exit(73);
    // Simulate losing the response, restarting and choosing another target.
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    desk.target=@"B";
    [desk.queue addObject:[@{@"text":@"stay here",@"target":@"B",@"png":png,@"safe_queue":@YES} mutableCopy]];
    if (![desk saveQueueToDisk]) exit(74);
    NSDictionary *check=@{@"client":@"receipts",@"batches":[desk receiptBatches:desk.queue]};
    NSDictionary *receipts=[desk bridge:check][@"receipts"];
    if (![receipts[key][@"id"] isEqual:reply[@"id"]]) exit(75);
    NSMutableDictionary *confirmed=[receipts[key] mutableCopy];
    confirmed[@"delivery"]=@"received";
    if (![desk applyReceipts:@{key:confirmed}]) exit(112);
    if (desk.queue.count!=1 || ![desk.queue.firstObject[@"text"] isEqual:@"stay here"]) exit(76);
    if ([desk applyReceipts:receipts] || ![desk discardQueueEntries:[desk.queue copy]]) exit(77);
    NSArray *restart=arRestartArguments(@"/tmp/With spaces/AgentReview.app",
        @{@"AR_MANUAL_ONLY":@"1",@"AGENTREVIEW_HOME":@"/tmp/profile one",@"AR_TARGET":@"wrong",
          @"T3CODE_THREAD_ID":@"not a target",@"AGENTREVIEW_PORT":@"59141"},@"ScreenCapture");
    if (![restart containsObject:@"AR_MANUAL_ONLY=1"] || ![restart containsObject:@"AGENTREVIEW_PORT=59141"] ||
        ![restart containsObject:@"AGENTREVIEW_HOME=/tmp/profile one"] || ![restart containsObject:@"AR_RECHECK_PERMISSION=ScreenCapture"] ||
        [restart containsObject:@"AR_TARGET=wrong"] || [restart containsObject:@"T3CODE_THREAD_ID=not a target"]) exit(161);
    [desk.queue addObject:[@{@"text":@"draft across restart",@"target":@"B",@"safe_queue":@YES,@"png":png} mutableCopy]];
    if (![desk prepareForRestart]) exit(162);
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count!=1 || ![desk.queue.firstObject[@"target"] isEqual:@"B"] ||
        ![desk.queue.firstObject[@"text"] isEqual:@"draft across restart"] ||
        ![arReadQueueImage(desk.queue.firstObject,NO) isEqual:png]) exit(163);
    if (![desk discardQueueEntries:[desk.queue copy]]) exit(164);
    setenv("AR_MANUAL_ONLY","1",1);
    [desk applyQuickReceiverDict:@{@"target":@"wrong",@"label":@"not allowed"}];
    if ([desk currentDestination].length || ![desk.target isEqual:@"B"]) exit(78);
    if (![desk bridge:@{@"client":@"bind",@"agent":@"t3",@"session":@"test"}][@"error"]) exit(79);
    unsetenv("AR_MANUAL_ONLY");
    NSLog(@"Exact receipt recovery and local-only receiver lock OK");
}

static void testRecovery(Desk *desk,NSData *png) {
    NSFileManager *fm=NSFileManager.defaultManager;
    NSMutableDictionary *intact=[@{@"text":@"Intact",@"target":@"A",@"png":png,@"safe_queue":@YES} mutableCopy];
    NSMutableDictionary *retry=[@{@"text":@"In flight",@"target":@"B",@"png":png,@"safe_queue":@YES,
                                   @"request_id":NSUUID.UUID.UUIDString} mutableCopy];
    [desk.queue addObjectsFromArray:@[intact,retry]];
    if (![desk saveQueueToDisk]) exit(60);
    NSString *inFlight=arQueueImagePath(retry,NO).lastPathComponent;
    NSString *oldFile=arQueueImagePath(intact,NO).lastPathComponent;
    NSData *index=[NSData dataWithContentsOfFile:queueStorePath()];
    NSMutableArray *rows=[[NSJSONSerialization JSONObjectWithData:index options:0 error:nil] mutableCopy];
    [rows addObject:@{@"text":NSNull.null,@"request_id":retry[@"request_id"],@"png":@12}];
    [[NSJSONSerialization dataWithJSONObject:rows options:0 error:nil] writeToFile:queueStorePath() atomically:YES];
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count!=1 || ![desk.queue.firstObject[@"text"] isEqual:@"Intact"] ||
        ![arReadQueueImage(desk.queue.firstObject,NO) isEqual:png] || desk.queueReadOnly ||
        ![fm fileExistsAtPath:[desk.recoveryDirectory stringByAppendingPathComponent:inFlight]]) exit(61);
    NSString *backup=desk.recoveryDirectory;
    [@"[{" writeToFile:queueStorePath() atomically:YES encoding:NSUTF8StringEncoding error:nil];
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count || !desk.recoveryDirectory || [backup isEqual:desk.recoveryDirectory] ||
        ![fm fileExistsAtPath:[desk.recoveryDirectory stringByAppendingPathComponent:oldFile]] ||
        ![fm fileExistsAtPath:[backup stringByAppendingPathComponent:inFlight]]) exit(62);
    [desk.queue addObject:[@{@"text":@"New",@"target":@"A",@"png":png,@"safe_queue":@YES} mutableCopy]];
    if (![desk saveQueueToDisk]) exit(63);
    NSString *path=arQueueImagePath(desk.queue.firstObject,NO);
    [fm removeItemAtPath:path error:nil];
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count!=1 || !desk.queue.firstObject[@"media_missing"]) exit(64);
    if (![desk discardQueueEntries:[desk.queue copy]]) exit(65);
    [fm removeItemAtPath:queueStorePath() error:nil];
    NSString *elsewhere=[supportDir() stringByAppendingPathComponent:@"unrelated.txt"];
    [@"safe" writeToFile:elsewhere atomically:YES encoding:NSUTF8StringEncoding error:nil];
    [fm createSymbolicLinkAtPath:queueStorePath() withDestinationPath:elsewhere error:nil];
    [desk loadQueueFromDisk];
    if (!desk.queueReadOnly || ![[NSString stringWithContentsOfFile:elsewhere encoding:NSUTF8StringEncoding error:nil] isEqual:@"safe"]) exit(66);
    [fm removeItemAtPath:queueStorePath() error:nil];
    desk.queueReadOnly=NO;
    desk.recoveryDirectory=nil;
    NSLog(@"Damaged index, partial batch quarantine, missing file and unsafe link recovery OK");
}

static NSView *practiceID(NSView *view, NSString *name) {
    if ([view.identifier isEqual:name]) return view;
    for (NSView *sub in view.subviews) {
        NSView *found=practiceID(sub,name);
        if (found) return found;
    }
    return nil;
}

static void practiceShot(NSView *root,NSString *name) {
    if (!getenv("AR_TEST_SHOTS")) return;
    [root displayIfNeeded];
    NSBitmapImageRep *rep=[root bitmapImageRepForCachingDisplayInRect:root.bounds];
    [root cacheDisplayInRect:root.bounds toBitmapImageRep:rep];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
        writeToFile:[NSString stringWithFormat:@"%s/%@.png",getenv("AR_TEST_SHOTS"),name] atomically:YES];
}

static void testPractice(Desk *desk, BOOL click) {
    NSString *oldTarget=desk.target;
    desk.target=@"must-not-send";
    NSArray *queue=[desk.queue copy];
    NSData *draft=[NSData dataWithContentsOfFile:desk.draftFile];
    NSInteger clipboard=NSPasteboard.generalPasteboard.changeCount;
    __block NSInteger step=0;
    NSString *note=L(@"把按钮改成「查看报告」",@"Rename the button to ‘View report’");
    NSTimer *timer=[NSTimer timerWithTimeInterval:0.12 repeats:YES block:^(NSTimer *tick) {
        NSWindow *win=NSApp.modalWindow;
        NSView *root=win.contentView;
        if (!root) return;
        switch (step++) {
        case 0: {
            NSView *area=practiceID(root,@"practiceSelection");
            if (!area || desk.activeCanvas || !desk.busy) exit(151);
            NSPoint start=[area convertPoint:click ? NSMakePoint(450,61) : NSMakePoint(480,110) toView:nil];
            NSPoint end=click ? start : [area convertPoint:NSMakePoint(140,16) toView:nil];
            [area mouseDown:dragEvent(win,NSEventTypeLeftMouseDown,start.x,start.y)];
            if (!click) [area mouseDragged:dragEvent(win,NSEventTypeLeftMouseDragged,end.x,end.y)];
            practiceShot(root,click ? @"practice_click" : @"practice_drag");
            [area mouseUp:dragEvent(win,NSEventTypeLeftMouseUp,end.x,end.y)];
            break;
        }
        case 1:
            if (!desk.activeCanvas || !desk.composeActiveInfo[@"practice"] || [desk.composeActiveInfo[@"target"] length] ||
                desk.composeActiveInfo[@"review_context"] || !desk.composeQueueBtn.hidden || !desk.composeMdBtn.hidden) exit(152);
            if (!click) {
                if (fabs(desk.activeCanvas.image.size.width/desk.activeCanvas.image.size.height-340./94.)>0.05) exit(153);
                [tick invalidate];
                [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
                break;
            }
            [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
            break;
        case 2:
            if (!desk.composeValLabel.stringValue.length) exit(154);
            desk.activeField.stringValue=note;
            if (desk.activeField.currentEditor)
                desk.activeField.currentEditor.selectedRange = NSMakeRange(note.length, 0);
            [desk controlTextDidChange:[NSNotification notificationWithName:NSControlTextDidChangeNotification
                                                                    object:desk.activeField]];
            if (desk.composeValLabel.stringValue.length) exit(160);
            practiceShot(root,@"practice_note");
            [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
            break;
        case 3:
            if (!practiceID(root,@"practiceResult")) exit(155);
            practiceShot(root,@"practice_result");
            [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
            break;
        case 4:
            if (![desk.activeField.stringValue isEqual:note]) exit(156);
            [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
            break;
        case 5:
            if (!practiceID(root,@"practiceResult")) exit(157);
            [tick invalidate];
            [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
            break;
        default: exit(158);
        }
    }];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSModalPanelRunLoopMode];
    [desk practiceCapture:nil];
    [timer invalidate];
    NSData *after=[NSData dataWithContentsOfFile:desk.draftFile];
    if (step!=(click ? 6 : 2) || desk.activeCanvas || desk.busy || desk.sending ||
        ![desk.target isEqual:@"must-not-send"] || ![desk.queue isEqual:queue] ||
        ((draft || after) && ![draft isEqual:after]) || clipboard!=NSPasteboard.generalPasteboard.changeCount) exit(159);
    desk.target=oldTarget;
    NSLog(@"Private practice selection, note validation, preview and cancel OK");
}

static void testMovie(Desk *desk) {
    const char *value = getenv("AR_TEST_CLIP");
    if (!value) return;
    NSString *path = [NSString stringWithUTF8String:value];
    NSMutableDictionary *entry = [@{@"video_path":path, @"owned_recording":@YES, @"window":@"private window",
        @"application":@"QA", @"duration_ms":@2000} mutableCopy];
    NSImage *thumbnail = [desk thumbnailForVideoAtPath:path];
    if (!thumbnail) exit(40);
    __block BOOL changed = NO, reviewed = NO;
    NSTimer *timer = [NSTimer timerWithTimeInterval:0.35 repeats:YES block:^(NSTimer *t) {
        NSView *root = NSApp.modalWindow.contentView;
        ARRegions *overlay = (ARRegions *)findView(root, ARRegions.class);
        if (overlay && !changed) {
            NSRect rect = overlay.mediaRect;
            if (NSIsEmptyRect(rect) || rect.size.height >= overlay.bounds.size.height-1) exit(41);
            NSPoint a = [overlay convertPoint:NSMakePoint(NSMinX(rect) + NSWidth(rect)*.12, NSMaxY(rect)-NSHeight(rect)*.21) toView:nil];
            NSPoint b = [overlay convertPoint:NSMakePoint(NSMinX(rect) + NSWidth(rect)*.37, NSMaxY(rect)-NSHeight(rect)*.55) toView:nil];
            [overlay mouseDown:dragEvent(overlay.window,NSEventTypeLeftMouseDown,a.x,a.y)];
            [overlay mouseUp:dragEvent(overlay.window,NSEventTypeLeftMouseUp,a.x,a.y)];
            if (!overlay.selecting) exit(42);
            [overlay mouseDown:dragEvent(overlay.window,NSEventTypeLeftMouseDown,b.x,b.y)];
            [overlay mouseUp:dragEvent(overlay.window,NSEventTypeLeftMouseUp,b.x,b.y)];
            if (overlay.regions.count!=1 || fabs([overlay.regions[0][0] doubleValue]-.12)>.01 ||
                fabs([overlay.regions[0][1] doubleValue]-.21)>.01) exit(43);
            [overlay undoRegion:nil];
            [overlay mouseDown:dragEvent(overlay.window,NSEventTypeLeftMouseDown,b.x,b.y)];
            [overlay mouseDragged:dragEvent(overlay.window,NSEventTypeLeftMouseDragged,a.x,a.y)];
            [overlay mouseUp:dragEvent(overlay.window,NSEventTypeLeftMouseUp,a.x,a.y)];
            if (overlay.regions.count!=1 || overlay.selecting || overlay.mouseDownCanMoveWindow) exit(44);
            desk.activeField.stringValue=@"遮挡窗口中的个人信息，检查按钮状态";
            if (getenv("AR_TEST_SHOTS")) {
                [root displayIfNeeded];
                NSBitmapImageRep *rep = [root bitmapImageRepForCachingDisplayInRect:root.bounds];
                [root cacheDisplayInRect:root.bounds toBitmapImageRep:rep];
                [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                    writeToFile:[NSString stringWithFormat:@"%s/recording.png",getenv("AR_TEST_SHOTS")] atomically:YES];
            }
            changed = YES;
            NSLog(@"Video letterboxing and two-click masks OK");
            [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
        } else if (findView(root,AVPlayerView.class)) {
            if (getenv("AR_TEST_SHOTS")) {
                [root displayIfNeeded];
                NSBitmapImageRep *rep = [root bitmapImageRepForCachingDisplayInRect:root.bounds];
                [root cacheDisplayInRect:root.bounds toBitmapImageRep:rep];
                [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                    writeToFile:[NSString stringWithFormat:@"%s/confirm_recording.png",getenv("AR_TEST_SHOTS")] atomically:YES];
            }
            NSLog(@"Rendered clip reached final confirmation");
            reviewed = YES;
            [t invalidate];
            [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
        }
    }];
    [[NSRunLoop mainRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
    [desk composeRecording:thumbnail durationMs:2000 info:entry];
    [timer invalidate];
    if (!reviewed || desk.queue.count!=1 || ![entry[@"prepared_digest"] length] || entry[@"window"] ||
        [NSFileManager.defaultManager fileExistsAtPath:path] ||
        ![NSFileManager.defaultManager fileExistsAtPath:entry[@"video_path"]]) exit(45);
    [desk.queue removeAllObjects];
    [desk loadQueueFromDisk];
    if (desk.queue.count!=1 || ![desk.queue[0][@"prepared_digest"] isEqual:entry[@"prepared_digest"]]) exit(46);
    if (![desk discardQueueEntries:[desk.queue copy]]) exit(49);
    if ([NSFileManager.defaultManager fileExistsAtPath:entry[@"video_path"]]) exit(47);
    NSLog(@"Confirmed masked recording, queue recovery and cleanup OK");
}

static NSDictionary *fakeWindow(pid_t pid,int wid,CGRect rect) {
    return @{(id)kCGWindowOwnerPID:@(pid),(id)kCGWindowNumber:@(wid),(id)kCGWindowLayer:@0,
        (id)kCGWindowBounds:CFBridgingRelease(CGRectCreateDictionaryRepresentation(rect))};
}
static void testWindowAnchors(void) {
    CGRect region=CGRectMake(-620,40,120,100);
    NSDictionary *expected=fakeWindow(41,123,CGRectMake(-700,10,320,260));
    NSDictionary *second=fakeWindow(41,124,CGRectMake(-700,10,320,260));
    NSDictionary *cover=fakeWindow(42,100,CGRectMake(-505,90,100,120));
    NSMutableDictionary *anchor=[arVisibleWindow(@[expected],41,region) mutableCopy];
    anchor[@"scale"]=@2;
    if (!arSameWindow(anchor,arVisibleWindow(@[expected,cover],41,region),2)) exit(60);
    if (arSameWindow(anchor,arVisibleWindow(@[second,expected],41,region),2)) exit(61);
    if (arSameWindow(anchor,arVisibleWindow(@[cover,expected],41,region),2)) exit(62);
    if (arSameWindow(anchor,anchor,1) || arSameWindow(anchor,nil,2)) exit(63);
    NSDictionary *moved=fakeWindow(41,123,CGRectMake(-699,10,320,260));
    if (arSameWindow(anchor,arVisibleWindow(@[moved],41,region),2)) exit(64);
    NSLog(@"Window identity, partial occlusion, new position and scale guards OK");
}
int main(void) {
    @autoreleasepool { testWindowAnchors(); }
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSUserDefaults.standardUserDefaults setVolatileDomain:@{ARLanguageKey:getenv("AR_TEST_EN") ? @"en" : @"zh"}
                                                      forName:NSArgumentDomain];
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
          NSMutableDictionary *draft = [@{@"text":@"project A", @"target":@"A", @"safe_queue":@YES,
              @"png":[pngFor(img) base64EncodedStringWithOptions:0], @"raw_png":@"omit", @"ocr_text":@"private"} mutableCopy];
          NSString *encoded=draft[@"png"];
          NSData *expected=[[NSData alloc] initWithBase64EncodedString:encoded options:0];
          draft[@"safe_baseline_png"] = encoded;
          draft[@"request_id"] = NSUUID.UUID.UUIDString;
          [desk.queue addObject:draft];
          if (![desk saveQueueToDisk]) exit(30);
          desk.target = @"B";
          if ([desk matchingQueue:YES].count) exit(31);
          [desk.queue removeAllObjects];
          [desk loadQueueFromDisk];
          desk.target = @"A";
          if ([desk matchingQueue:YES].count != 1 || desk.queue[0][@"png"] || ![arReadQueueImage(desk.queue[0],NO) isEqual:expected] ||
              desk.queue[0][@"raw_png"] || desk.queue[0][@"ocr_text"]) exit(32);
          if (desk.queue[0][@"safe_baseline_png"] || ![arReadQueueImage(desk.queue[0],YES) isEqual:expected]) exit(51);
          NSMutableDictionary *newer = [@{@"text":@"new", @"target":@"A", @"png":encoded} mutableCopy];
          [desk.queue addObject:newer];
          if ([desk matchingQueue:YES].count != 1 || [desk matchingQueue:NO].count != 1 ||
              [desk matchingQueue:NO].firstObject != newer) exit(52);
          desk.target=@"B";
          newer[@"source_candidates"]=@[@{@"path":@"old-project"}];
          newer[@"ocr_text"]=@"original";
          if ([desk applyQueueEdit:desk.queue[0] text:@"wrong" move:YES]) exit(85);
          if (![desk applyQueueEdit:newer text:@"different" move:YES] ||
              ![newer[@"target"] isEqual:@"B"] || newer[@"ocr_text"] || newer[@"source_candidates"] ||
              ![newer[@"minimal"] boolValue] || ![desk.queue[0][@"target"] isEqual:@"A"]) exit(86);
          [desk undoQueueEdit:nil];
          if (![newer[@"target"] isEqual:@"A"] || ![newer[@"text"] isEqual:@"new"] ||
              ![newer[@"ocr_text"] isEqual:@"original"] || desk.queueEditBefore) exit(87);
          desk.target=@"A";
          desk.sending = YES;
          [desk clearQueueAll:nil];
          NSButton *del = [NSButton new]; del.tag = 1;
          [desk removeQueueItem:del];
          if (desk.queue.count!=2) exit(53);
          desk.sending = NO;
          if (![desk discardQueueEntries:[desk matchingQueue:YES]] || desk.queue.count!=1 ||
              desk.queue.firstObject != newer) exit(54);
          [desk.queue removeAllObjects];
          [desk saveQueueToDisk];
          if ([NSFileManager.defaultManager contentsOfDirectoryAtPath:[supportDir() stringByAppendingPathComponent:@"queue-media"] error:nil].count) exit(55);
          testRecovery(desk,expected);
          testStartupReceipts(desk,expected);
          testEvidence(desk,expected);
          testReviewDock(desk,expected);
          testLiveElements();
          testLiveCaptureAndQuickPopover(desk,img);
          desk.target = nil;
          NSLog(@"Queue isolation and restart OK");
          testPractice(desk,NO);
          testPractice(desk,YES);
          testMovie(desk);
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
