// Live scroll-passthrough continuous annotation, inline quick-note popover,
// and passthrough resizable recording frame — included inside Desk (Desktop.m).

@interface ARLiveOverlayView : NSView
@property NSRect dragRect;
@property NSRect hoverRect;
@property(copy) NSString *hoverLabel;
@property(copy) NSString *hintText;
@property BOOL showHint;
@end

@implementation ARLiveOverlayView
- (BOOL)isOpaque { return NO; }
- (void)drawRect:(NSRect)dirtyRect {
    if (!NSIsEmptyRect(self.hoverRect) && NSIsEmptyRect(self.dragRect)) {
        NSRect hr = NSInsetRect(self.hoverRect, -3.0, -3.0);
        NSBezierPath *hp = [NSBezierPath bezierPathWithRoundedRect:hr xRadius:7 yRadius:7];
        [[NSColor colorWithRed:0.231 green:0.510 blue:0.965 alpha:0.09] setFill];
        [hp fill];
        // Dual-contrast halo so highlight pops cleanly on both Light and Dark apps
        NSBezierPath *outerHalo = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(hr, -1.0, -1.0) xRadius:8 yRadius:8];
        [[NSColor colorWithWhite:1.0 alpha:0.72] setStroke];
        outerHalo.lineWidth = 1.0;
        [outerHalo stroke];
        [[NSColor colorWithRed:0.231 green:0.510 blue:0.965 alpha:0.92] setStroke];
        hp.lineWidth = 1.75;
        [hp stroke];
        if (self.hoverLabel.length) {
            NSDictionary *attrs = @{NSFontAttributeName:[NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold],
                                    NSForegroundColorAttributeName:NSColor.whiteColor};
            CGFloat width = MIN(NSWidth(self.bounds)-12,ceil([self.hoverLabel sizeWithAttributes:attrs].width)+22);
            CGFloat x = MAX(6,MIN(NSMinX(hr),NSWidth(self.bounds)-width-6));
            CGFloat y = NSMaxY(hr)+6;
            if (y+25>NSHeight(self.bounds)) y=MAX(6,NSMinY(hr)-30);
            NSRect badgeR = NSMakeRect(x, y, width, 24);
            NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:badgeR xRadius:7 yRadius:7];
            [NSGraphicsContext saveGraphicsState];
            NSShadow *bsh = [NSShadow new];
            bsh.shadowBlurRadius = 8.0;
            bsh.shadowOffset = NSMakeSize(0, -2.0);
            bsh.shadowColor = [NSColor colorWithWhite:0 alpha:0.28];
            [bsh set];
            [[NSColor colorWithRed:0.075 green:0.094 blue:0.133 alpha:0.94] setFill];
            [bp fill];
            [NSGraphicsContext restoreGraphicsState];
            [[NSColor colorWithWhite:1.0 alpha:0.16] setStroke];
            bp.lineWidth = 0.85;
            [bp stroke];
            [self.hoverLabel drawInRect:NSMakeRect(x+11,y+4,width-22,16) withAttributes:attrs];
        }
    }
    if (!NSIsEmptyRect(self.dragRect)) {
        NSBezierPath *dp = [NSBezierPath bezierPathWithRoundedRect:self.dragRect xRadius:6 yRadius:6];
        [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:0.10] setFill];
        [dp fill];
        [[NSColor colorWithRed:0.231 green:0.510 blue:0.965 alpha:0.95] setStroke];
        dp.lineWidth = 1.75;
        [dp stroke];
        NSString *dim = [NSString stringWithFormat:@"%d × %d pt",
                         (int)round(self.dragRect.size.width), (int)round(self.dragRect.size.height)];
        NSDictionary *da = @{
            NSFontAttributeName : [NSFont monospacedDigitSystemFontOfSize:11 weight:NSFontWeightSemibold],
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize dsz = [dim sizeWithAttributes:da];
        CGFloat bw = dsz.width + 16, bh = 22;
        CGFloat bx = MIN(NSMaxX(self.bounds) - bw - 8, MAX(8, NSMinX(self.dragRect)));
        CGFloat by = NSMaxY(self.dragRect) + 6;
        if (by + bh > NSMaxY(self.bounds) - 8)
            by = MAX(8, NSMinY(self.dragRect) - bh - 6);
        NSBezierPath *tag = [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(bx, by, bw, bh) xRadius:6 yRadius:6];
        [[NSColor colorWithRed:0.08 green:0.10 blue:0.14 alpha:0.94] setFill];
        [tag fill];
        [[NSColor colorWithWhite:1.0 alpha:0.16] setStroke];
        tag.lineWidth = 0.85;
        [tag stroke];
        [dim drawAtPoint:NSMakePoint(bx + 8, by + 4) withAttributes:da];
    }
    if (self.showHint && self.hintText.length) {
        NSDictionary *ha = @{
            NSFontAttributeName : [NSFont systemFontOfSize:12 weight:NSFontWeightMedium],
            NSForegroundColorAttributeName : [NSColor colorWithWhite:0.96 alpha:1.0],
        };
        NSSize hsz = [self.hintText sizeWithAttributes:ha];
        CGFloat pw = hsz.width + 28, ph = 30;
        NSRect pr = NSMakeRect(floor((NSWidth(self.bounds) - pw) * 0.5),
                               NSMaxY(self.bounds) - ph - 44, pw, ph);
        NSBezierPath *pill = [NSBezierPath bezierPathWithRoundedRect:pr xRadius:15 yRadius:15];
        [NSGraphicsContext saveGraphicsState];
        NSShadow *hsh = [NSShadow new];
        hsh.shadowBlurRadius = 12.0;
        hsh.shadowOffset = NSMakeSize(0, -3.0);
        hsh.shadowColor = [NSColor colorWithWhite:0 alpha:0.32];
        [hsh set];
        [[NSColor colorWithRed:0.075 green:0.090 blue:0.125 alpha:0.94] setFill];
        [pill fill];
        [NSGraphicsContext restoreGraphicsState];
        [[NSColor colorWithWhite:1.0 alpha:0.16] setStroke];
        pill.lineWidth = 0.9;
        [pill stroke];
        [self.hintText drawAtPoint:NSMakePoint(pr.origin.x + 14, pr.origin.y + 7) withAttributes:ha];
    }
}
@end

@interface ARRecordHandleView : NSView
@property(copy) void (^onDrag)(NSPoint delta);
@property NSInteger handleKind; // 0=move, 1=L, 2=R, 3=B, 4=T, 5=TL, 6=TR, 7=BL, 8=BR
@property NSPoint lastScreenPt;
@property BOOL dragging;
@end

@implementation ARRecordHandleView
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (void)mouseDown:(NSEvent *)e {
    self.dragging = YES;
    self.lastScreenPt = [self.window convertPointToScreen:e.locationInWindow];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!self.dragging) return;
    NSPoint cur = [self.window convertPointToScreen:e.locationInWindow];
    NSPoint d = NSMakePoint(cur.x - self.lastScreenPt.x, cur.y - self.lastScreenPt.y);
    self.lastScreenPt = cur;
    if (self.onDrag) self.onDrag(d);
}
- (void)mouseUp:(NSEvent *)e {
    self.dragging = NO;
}
- (void)resetCursorRects {
    if (self.handleKind == 0) {
        [self addCursorRect:self.bounds cursor:NSCursor.openHandCursor];
    } else if (self.handleKind >= 5) {
        [self addCursorRect:self.bounds cursor:NSCursor.crosshairCursor];
    }
}
- (void)drawRect:(NSRect)dirtyRect {
    if (self.handleKind == 0) {
        NSRect pill = NSMakeRect(floor((NSWidth(self.bounds) - 36.0) * 0.5), 2.0, 36.0, 6.0);
        NSBezierPath *bp = [NSBezierPath bezierPathWithRoundedRect:pill xRadius:3.0 yRadius:3.0];
        [[NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:0.95] setFill];
        [bp fill];
        [[NSColor colorWithWhite:1.0 alpha:0.85] setStroke];
        bp.lineWidth = 0.8;
        [bp stroke];
    } else if (self.handleKind >= 5) {
        NSBezierPath *dot = [NSBezierPath bezierPathWithOvalInRect:NSInsetRect(self.bounds, 2, 2)];
        [[NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0] setFill];
        [dot fill];
        [NSColor.whiteColor setStroke];
        dot.lineWidth = 1.5;
        [dot stroke];
    }
}
@end

static NSRect arClampRectToDisplay(NSRect r) {
    NSScreen *best = NSScreen.mainScreen ?: NSScreen.screens.firstObject;
    CGFloat bestArea = -1.0;
    for (NSScreen *s in NSScreen.screens) {
        NSRect inter = NSIntersectionRect(s.frame, r);
        CGFloat area = inter.size.width * inter.size.height;
        if (area > bestArea) {
            bestArea = area;
            best = s;
        }
    }
    if (!best) return r;
    NSRect lim = best.visibleFrame;
    r.size.width = MAX(60.0, MIN(r.size.width, lim.size.width));
    r.size.height = MAX(60.0, MIN(r.size.height, lim.size.height));
    r.origin.x = MAX(lim.origin.x, MIN(r.origin.x, NSMaxX(lim) - r.size.width));
    r.origin.y = MAX(lim.origin.y, MIN(r.origin.y, NSMaxY(lim) - r.size.height));
    return NSIntegralRect(r);
}

static Desk *gLiveAnnotateDesk = nil;

static CGEventRef arLiveAnnotateTapCallback(CGEventTapProxy proxy, CGEventType type,
                                            CGEventRef event, void *refcon) {
    if (type == kCGEventTapDisabledByTimeout || type == kCGEventTapDisabledByUserInput) {
        Desk *d = gLiveAnnotateDesk;
        if (d && d.liveEventTap)
            CGEventTapEnable(d.liveEventTap, true);
        return event;
    }
    Desk *d = gLiveAnnotateDesk;
    if (!d || !d.continuousAnnotating)
        return event;
    return [d handleLiveTapEvent:event type:type];
}

// Helper methods implemented inside @implementation Desk
#define AR_LIVE_CAPTURE_METHODS \
- (BOOL)pointInOwnPanels:(NSPoint)appKitPt { \
    if (self.dockPanel.isVisible && NSPointInRect(appKitPt, self.dockPanel.frame)) return YES; \
    if (self.quickNotePanel.isVisible && NSPointInRect(appKitPt, self.quickNotePanel.frame)) return YES; \
    if (self.client.isVisible && NSPointInRect(appKitPt, self.client.frame)) return YES; \
    if (self.queueWindow.isVisible && NSPointInRect(appKitPt, self.queueWindow.frame)) return YES; \
    return NO; \
} \
- (void)startContinuousAnnotation:(id)sender { \
    if (self.continuousAnnotating) { \
        [self stopContinuousAnnotation:nil]; \
        return; \
    } \
    if (self.binding || self.busy || self.sending || self.recSession) return; \
    if (![self ensureScreenPermission]) return; \
    if (self.recPrepActive) [self cancelRecordingPrep:nil]; \
    [self stopLiveSessionsTimer]; \
    [self.client orderOut:nil]; \
    /* Requires Accessibility for true 120Hz OS-level scroll/page passthrough; otherwise fall back cleanly. */ \
    if (!AXIsProcessTrusted()) { \
        [self captureFrozenNow:sender]; \
        return; \
    } \
    CGEventMask mask = CGEventMaskBit(kCGEventLeftMouseDown) | \
                       CGEventMaskBit(kCGEventLeftMouseDragged) | \
                       CGEventMaskBit(kCGEventLeftMouseUp) | \
                       CGEventMaskBit(kCGEventScrollWheel) | CGEventMaskBit(kCGEventKeyDown); \
    gLiveAnnotateDesk = self; \
    CFMachPortRef tap = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap, \
                                         kCGEventTapOptionDefault, mask, \
                                         arLiveAnnotateTapCallback, NULL); \
    if (!tap) { \
        gLiveAnnotateDesk = nil; \
        [self captureFrozenNow:sender]; \
        return; \
    } \
    self.liveEventTap = tap; \
    self.liveTapSource = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0); \
    CFRunLoopAddSource(CFRunLoopGetMain(), self.liveTapSource, kCFRunLoopCommonModes); \
    CGEventTapEnable(tap, true); \
    self.continuousAnnotating = YES; \
    self.livePID = [self liveTarget].processIdentifier; \
    self.liveWindow = NSZeroRect; \
    __weak Desk *weakDesk = self; \
    self.liveTimer = [NSTimer timerWithTimeInterval:1.0/30 repeats:YES block:^(NSTimer *timer) { \
        [weakDesk tickLiveSelection]; \
    }]; \
    [NSRunLoop.mainRunLoop addTimer:self.liveTimer forMode:NSRunLoopCommonModes]; \
    self.liveDragging = NO; \
    self.liveOverlayWindows = [NSMutableArray array]; \
    self.liveOverlayViews = [NSMutableArray array]; \
    NSScreen *mouseScreen = NSScreen.mainScreen ?: NSScreen.screens.firstObject; \
    for (NSScreen *s in NSScreen.screens) { \
        if (NSPointInRect(NSEvent.mouseLocation, s.frame)) mouseScreen = s; \
    } \
    NSString *hint = L(@"单击选元素 · Tab 换层 · 拖拽框选 · 滚动翻页 · ⌘点穿透 · F 冻结 · Esc 退出", \
                       @"Click element · Tab layers · Drag · Scroll · ⌘+Click pass-through · F freeze · Esc"); \
    for (NSScreen *s in NSScreen.screens) { \
        NSWindow *w = [[NSWindow alloc] initWithContentRect:s.frame \
                                                  styleMask:NSWindowStyleMaskBorderless \
                                                    backing:NSBackingStoreBuffered \
                                                      defer:NO]; \
        w.level = NSFloatingWindowLevel + 1; \
        w.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | \
                               NSWindowCollectionBehaviorFullScreenAuxiliary; \
        w.opaque = NO; \
        w.backgroundColor = NSColor.clearColor; \
        w.ignoresMouseEvents = YES; \
        ARLiveOverlayView *ov = [[ARLiveOverlayView alloc] initWithFrame:NSMakeRect(0, 0, s.frame.size.width, s.frame.size.height)]; \
        ov.hintText = hint; \
        ov.showHint = (s == mouseScreen); \
        w.contentView = ov; \
        [w orderFrontRegardless]; \
        [self.liveOverlayWindows addObject:w]; \
        [self.liveOverlayViews addObject:ov]; \
    } \
    [self layoutFloatingDock]; \
    [self syncFloatingDock]; \
} \
- (void)stopContinuousAnnotation:(id)sender { \
    if (!self.continuousAnnotating) return; \
    self.continuousAnnotating = NO; \
    [self.liveTimer invalidate]; \
    self.liveTimer = nil; \
    self.livePressed = nil; \
    self.liveCapturing = NO; \
    [self invalidateLiveSelection]; \
    self.liveDragging = NO; \
    if (self.liveEventTap) { \
        CGEventTapEnable(self.liveEventTap, false); \
        if (self.liveTapSource) { \
            CFRunLoopRemoveSource(CFRunLoopGetMain(), self.liveTapSource, kCFRunLoopCommonModes); \
            CFRelease(self.liveTapSource); \
            self.liveTapSource = NULL; \
        } \
        CFRelease(self.liveEventTap); \
        self.liveEventTap = NULL; \
    } \
    if (gLiveAnnotateDesk == self) gLiveAnnotateDesk = nil; \
    for (NSWindow *w in self.liveOverlayWindows) [w orderOut:nil]; \
    self.liveOverlayWindows = nil; \
    self.liveOverlayViews = nil; \
    [self dismissQuickNotePopover]; \
    [self layoutFloatingDock]; \
    [self syncFloatingDock]; \
} \
- (void)clearLiveDragVisuals { \
    for (ARLiveOverlayView *ov in self.liveOverlayViews) { \
        if (!NSIsEmptyRect(ov.dragRect)) { \
            ov.dragRect = NSZeroRect; \
            [ov setNeedsDisplay:YES]; \
        } \
    } \
} \
- (CGEventRef)handleLiveTapEvent:(CGEventRef)event type:(CGEventType)type { \
    if (type == kCGEventScrollWheel) { \
        if (!self.liveCapturing) { self.livePressed=nil; [self invalidateLiveSelection]; } \
        return event; \
    } \
    if (type == kCGEventKeyDown) { \
        if (self.quickNotePanel.isVisible && [self.quickNotePanel.firstResponder isKindOfClass:NSTextView.class] \
            && [(NSTextView *)self.quickNotePanel.firstResponder hasMarkedText]) return event; \
        int64_t key = CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode); \
        CGEventFlags flags = CGEventGetFlags(event); \
        BOOL hasMod = (flags & (kCGEventFlagMaskCommand | kCGEventFlagMaskControl | kCGEventFlagMaskAlternate)) != 0; \
        if (key == kVK_Tab && !hasMod && self.liveCandidates.count>1 && !self.liveDragging && !self.quickNotePanel.isVisible) { \
            NSUInteger n = self.liveCandidates.count; \
            self.liveDepth=(self.liveDepth+((flags & kCGEventFlagMaskShift) ? n-1 : 1))%n; \
            [self paintLiveSelection]; \
            return NULL; \
        } \
        if (key == kVK_Escape) { \
            if (self.quickNotePanel.isVisible) { \
                dispatch_async(dispatch_get_main_queue(), ^{ [self dismissQuickNotePopover]; }); \
            } else { \
                dispatch_async(dispatch_get_main_queue(), ^{ [self stopContinuousAnnotation:nil]; }); \
            } \
            return NULL; \
        } \
        if (key == kVK_ANSI_F && !hasMod && !self.quickNotePanel.isVisible && !self.liveDragging) { \
            dispatch_async(dispatch_get_main_queue(), ^{ \
                [self stopContinuousAnnotation:nil]; \
                [self captureFrozenNow:nil]; \
            }); \
            return NULL; \
        } \
        if (!self.liveCapturing && !self.liveDragging && !self.quickNotePanel.isVisible) [self invalidateLiveSelection]; \
        /* Pass all page-navigation, scroll, search, and app-switch shortcuts straight through! */ \
        return event; \
    } \
    if (self.quickNotePanel.isVisible || self.liveCapturing) return event; \
    CGPoint qPt = CGEventGetLocation(event); \
    CGFloat primaryTop = NSScreen.screens.count ? NSMaxY(NSScreen.screens.firstObject.frame) : 0.0; \
    NSPoint appPt = NSMakePoint(qPt.x, primaryTop - qPt.y); \
    CGEventFlags flags = CGEventGetFlags(event); \
    BOOL passthroughMod = (flags & kCGEventFlagMaskCommand) != 0; \
    if (type == kCGEventLeftMouseDown) { \
        NSRunningApplication *target=[self liveTarget]; \
        if (target.processIdentifier!=self.livePID) { \
            [self invalidateLiveSelection]; \
            self.livePID=target.processIdentifier; \
            self.liveWindow=NSZeroRect; \
        } \
        if (passthroughMod || [self pointInOwnPanels:appPt] || arLiveChrome(self.liveWindow,qPt) || \
            (!NSIsEmptyRect(self.liveWindow) && !NSPointInRect(qPt, self.liveWindow)) || \
            !target || [self blockedCapture:target.bundleIdentifier]) { \
            [self invalidateLiveSelection]; \
            return event; \
        } \
        self.liveDragging = YES; \
        self.liveClick = nil; \
        self.livePressed = self.liveDepth<self.liveCandidates.count ? self.liveCandidates[self.liveDepth] : nil; \
        if (self.livePressed && (!NSPointInRect(qPt,NSInsetRect([self.livePressed[@"rect"] rectValue],-4,-4)) || \
            [self liveTarget].processIdentifier!=self.livePID)) self.livePressed=nil; \
        self.liveDragStartQuartz = NSMakePoint(qPt.x, qPt.y); \
        self.liveDragCurQuartz = self.liveDragStartQuartz; \
        return NULL; \
    } \
    if (type == kCGEventLeftMouseDragged && self.liveDragging) { \
        self.liveDragCurQuartz = NSMakePoint(qPt.x, qPt.y); \
        NSRect qRect = NSMakeRect(MIN(self.liveDragStartQuartz.x, qPt.x), \
                                  MIN(self.liveDragStartQuartz.y, qPt.y), \
                                  fabs(qPt.x - self.liveDragStartQuartz.x), \
                                  fabs(qPt.y - self.liveDragStartQuartz.y)); \
        NSRect appRect = NSMakeRect(qRect.origin.x, primaryTop - NSMaxY(qRect), qRect.size.width, qRect.size.height); \
        { \
            for (NSUInteger i = 0; i < self.liveOverlayWindows.count; i++) { \
                NSWindow *w = self.liveOverlayWindows[i]; \
                ARLiveOverlayView *ov = self.liveOverlayViews[i]; \
                ov.hoverRect = NSZeroRect; \
                ov.dragRect = NSIntersectionRect([w convertRectFromScreen:appRect], ov.bounds); \
                [ov setNeedsDisplay:YES]; \
            } \
        } \
        return NULL; \
    } \
    if (type == kCGEventLeftMouseUp && self.liveDragging) { \
        self.liveDragging = NO; \
        NSDictionary *pressed = self.livePressed; \
        self.livePressed = nil; \
        NSPoint startQ = self.liveDragStartQuartz; \
        NSRect qRect = NSMakeRect(MIN(startQ.x, qPt.x), MIN(startQ.y, qPt.y), \
                                  fabs(qPt.x - startQ.x), fabs(qPt.y - startQ.y)); \
        [self clearLiveDragVisuals]; \
        if ([self liveTarget].processIdentifier!=self.livePID) { \
            [self invalidateLiveSelection]; \
            return NULL; \
        } \
        if (qRect.size.width >= 6 && qRect.size.height >= 6) { \
            [self captureLiveRegionAndShowQuickPopover:qRect element:nil]; \
        } else if (MAX(NSWidth(qRect),NSHeight(qRect))<6) { \
            if (pressed && [self liveTarget].processIdentifier==self.livePID) \
                [self captureLiveRegionAndShowQuickPopover:[pressed[@"rect"] rectValue] element:pressed]; \
            else { \
                self.liveClick=[NSValue valueWithPoint:startQ]; \
                self.liveProbeTime=0; \
                dispatch_async(dispatch_get_main_queue(), ^{ [self tickLiveSelection]; }); \
            } \
        } else [self paintLiveSelection]; \
        return NULL; \
    } \
    return event; \
} \
- (void)captureLiveRegionAndShowQuickPopover:(NSRect)qRect element:(NSDictionary *)picked { \
    NSRunningApplication *targetApp = [self liveTarget]; \
    if (!targetApp || self.liveCapturing) return; \
    if (arScaleOfRegion(qRect)<=0) { \
        [self flashDockToast:L(@"请在同一块屏幕内框选",@"Select within one display")]; \
        return; \
    } \
    self.liveCapturing = YES; \
    [self invalidateLiveSelection]; \
    NSUInteger epoch = self.liveEpoch; \
    NSString *destination = [self currentDestination]; \
    NSDictionary *review = [self currentReviewContext] ?: @{}; \
    dispatch_async(dispatch_get_main_queue(), ^{ \
    if (!self.continuousAnnotating || self.liveEpoch!=epoch) return; \
    if ([self liveTarget].processIdentifier!=targetApp.processIdentifier) { self.liveCapturing=NO; return; } \
    if ([self blockedCapture:targetApp.bundleIdentifier]) { \
        self.liveCapturing=NO; \
        [self flashDockToast:L(@"此应用已禁止采集", @"Capture blocked for this app")]; \
        return; \
    } \
    self.lastTargetApp = targetApp; \
    for (NSWindow *w in self.liveOverlayWindows) [w orderOut:nil]; \
    CGFloat sc = arScaleOfRegion(NSRectToCGRect(qRect)); \
    BOOL isDark = arIsDarkAppearance(nil); \
    /* Run screen capture and AX/window metadata in parallel off the main thread (0ms UI stall). */ \
    dispatch_group_t grp = dispatch_group_create(); \
    __block NSImage *capturedImg = nil; \
    __block NSMutableDictionary *info = nil; \
    dispatch_group_enter(grp); \
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{ \
        CGImageRef cg = captureGlobalQuartzRectSCK(NSRectToCGRect(qRect)); \
        capturedImg = cg ? [[NSImage alloc] initWithCGImage:cg size:qRect.size] : nil; \
        if (cg) CGImageRelease(cg); \
        dispatch_group_leave(grp); \
    }); \
    dispatch_group_enter(grp); \
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{ \
        NSMutableDictionary *meta = contextForApp(targetApp); \
        if (picked) { \
            meta[@"kind"] = @"desktop_element"; \
            if (picked[@"meta"]) meta[@"element"] = picked[@"meta"]; \
            if ([picked[@"url"] length]) meta[@"url"] = picked[@"url"]; \
            if ([picked[@"is_visual"] boolValue] && [picked[@"text"] length]) meta[@"ocr_text"] = picked[@"text"]; \
        } \
        NSArray *visibleWindows = CGPreflightScreenCaptureAccess() ? arVisibleWindows() : nil; \
        meta[@"screen_rect"] = @[ @(qRect.origin.x), @(qRect.origin.y), @(qRect.size.width), @(qRect.size.height) ]; \
        NSDictionary *winMeta = arVisibleWindow(visibleWindows, targetApp.processIdentifier, NSRectToCGRect(qRect)); \
        if (winMeta) [meta addEntriesFromDictionary:winMeta]; \
        meta[@"size_pt"] = @[ @(round(qRect.size.width)), @(round(qRect.size.height)) ]; \
        meta[@"scale"] = @(sc > 0 ? sc : 2.0); \
        meta[@"appearance"] = isDark ? @"dark" : @"light"; \
        info = meta; \
        dispatch_group_leave(grp); \
    }); \
    dispatch_group_notify(grp, dispatch_get_main_queue(), ^{ \
        if (!self.continuousAnnotating || self.liveEpoch != epoch) return; \
        self.liveCapturing = NO; \
        for (NSWindow *w in self.liveOverlayWindows) [w orderFrontRegardless]; \
        if (![destination isEqual:[self currentDestination]] || ![review isEqual:([self currentReviewContext] ?: @{})] || \
            [self liveTarget].processIdentifier != targetApp.processIdentifier) { \
            [self flashDockToast:L(@"窗口或会话已切换，请重新选择",@"Window or session changed. Select again.")]; \
            return; \
        } \
        if (!capturedImg) { \
            [self flashDockToast:L(@"截图失败，请检查录屏权限", @"Capture failed")]; \
            return; \
        } \
        [self showQuickNotePopoverForImage:capturedImg info:info ?: [NSMutableDictionary dictionary] quartzRect:qRect]; \
    }); \
    }); \
} \
- (void)dismissQuickNotePopover { \
    [self.quickNotePanel orderOut:nil]; \
    self.quickNotePanel = nil; \
    self.quickNoteRoot = nil; \
    self.quickNoteThumbBox = nil; \
    self.quickNoteThumbHit = nil; \
    self.quickNoteHeaderLbl = nil; \
    self.quickNoteSubLbl = nil; \
    self.quickNoteCloseBtn = nil; \
    self.quickNoteField = nil; \
    self.quickNoteFieldBox = nil; \
    self.quickNoteThumbView = nil; \
    self.quickNoteSecretStrip = nil; \
    self.quickNoteSecretBadge = nil; \
    self.quickNoteRedactBtn = nil; \
    self.quickNoteSecretRects = nil; \
    self.quickNoteImage = nil; \
    self.quickNoteInfo = nil; \
} \
- (void)updateQuickNoteSecretLayoutAnimated:(BOOL)animated { \
    NSPanel *panel = self.quickNotePanel; \
    if (!panel || !self.quickNoteRoot) return; \
    BOOL showStrip = self.quickNoteSecretBadge && !self.quickNoteSecretBadge.hidden; \
    BOOL redacted = showStrip && (!self.quickNoteRedactBtn || self.quickNoteRedactBtn.hidden); \
    CGFloat W = 372.0; \
    CGFloat targetH = showStrip ? 168.0 : 128.0; \
    NSRect pf = panel.frame; \
    CGFloat topY = NSMaxY(pf); \
    NSRect newF = NSMakeRect(pf.origin.x, topY - targetH, W, targetH); \
    if (self.quickNoteSecretStrip) { \
        self.quickNoteSecretStrip.hidden = !showStrip; \
        if (redacted) { \
            self.quickNoteSecretStrip.bgColor = [NSColor.systemGreenColor colorWithAlphaComponent:0.11]; \
            self.quickNoteSecretStrip.borderColor = [NSColor.systemGreenColor colorWithAlphaComponent:0.32]; \
        } else { \
            self.quickNoteSecretStrip.bgColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.11]; \
            self.quickNoteSecretStrip.borderColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.34]; \
        } \
        [self.quickNoteSecretStrip setNeedsDisplay:YES]; \
    } \
    void (^applyFrames)(void) = ^{ \
        self.quickNoteRoot.frame = NSMakeRect(0, 0, W, targetH); \
        self.quickNoteThumbBox.frame = NSMakeRect(12, targetH - 50, 52, 38); \
        self.quickNoteThumbHit.frame = self.quickNoteThumbBox.frame; \
        self.quickNoteHeaderLbl.frame = NSMakeRect(72, targetH - 29, W - 108, 17); \
        self.quickNoteSubLbl.frame = NSMakeRect(72, targetH - 46, W - 84, 15); \
        self.quickNoteCloseBtn.frame = NSMakeRect(W - 32, targetH - 31, 22, 22); \
        self.quickNoteFieldBox.frame = NSMakeRect(12, targetH - 88, W - 24, 30); \
        if (self.quickNoteSecretStrip) \
            self.quickNoteSecretStrip.frame = NSMakeRect(12, 46, W - 24, 28); \
    }; \
    if (animated && fabs(pf.size.height - targetH) > 0.5) { \
        [NSAnimationContext runAnimationGroup:^(NSAnimationContext *ctx) { \
            ctx.duration = 0.16; \
            ctx.timingFunction = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut]; \
            [panel.animator setFrame:newF display:YES]; \
            applyFrames(); \
        } completionHandler:nil]; \
    } else { \
        [panel setFrame:newF display:YES]; \
        applyFrames(); \
    } \
    [self.quickNoteRoot setNeedsDisplay:YES]; \
} \
- (void)showQuickNotePopoverForImage:(NSImage *)img info:(NSMutableDictionary *)info quartzRect:(NSRect)qRect { \
    [self dismissQuickNotePopover]; \
    info[@"target"] = [self currentDestination]; \
    NSDictionary *rctx = [self currentReviewContext]; \
    if (rctx) { \
        info[@"review_context"] = rctx; \
        info[@"receiver_label"] = [self.activeReview[@"agent_label"] length] \
            ? self.activeReview[@"agent_label"] : (self.label ?: L(@"手动复制", @"Copy")); \
    } else { \
        info[@"receiver_label"] = self.label ?: L(@"手动复制", @"Copy"); \
    } \
    self.quickNoteImage = img; \
    self.quickNoteInfo = info; \
    CGFloat W = 372, H = 128; \
    CGFloat primaryTop = NSScreen.screens.count ? NSMaxY(NSScreen.screens.firstObject.frame) : 0.0; \
    NSRect appBox = NSMakeRect(qRect.origin.x, primaryTop - NSMaxY(qRect), qRect.size.width, qRect.size.height); \
    NSScreen *sc = NSScreen.mainScreen ?: NSScreen.screens.firstObject; \
    for (NSScreen *s in NSScreen.screens) { \
        if (NSIntersectsRect(s.frame, appBox)) { sc = s; break; } \
    } \
    NSRect vis = sc.visibleFrame; \
    CGFloat px = NSMaxX(appBox) + 12.0; \
    if (px + W > NSMaxX(vis) - 12.0) px = NSMinX(appBox) - W - 12.0; \
    px = MAX(vis.origin.x + 12.0, MIN(px, NSMaxX(vis) - W - 12.0)); \
    CGFloat py = MAX(vis.origin.y + 12.0, MIN(NSMaxY(appBox) - H, NSMaxY(vis) - H - 12.0)); \
    NSPanel *panel = [[NSPanel alloc] initWithContentRect:NSMakeRect(px, py, W, H) \
                                                styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView \
                                                  backing:NSBackingStoreBuffered \
                                                    defer:NO]; \
    panel.titleVisibility = NSWindowTitleHidden; \
    panel.titlebarAppearsTransparent = YES; \
    panel.level = NSFloatingWindowLevel + 2; \
    panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary; \
    panel.movableByWindowBackground = YES; \
    panel.hidesOnDeactivate = NO; \
    ARDynamicBox *root = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)]; \
    root.bgColor = arCardBg(); \
    root.borderColor = arCardBorder(); \
    root.borderWidth = 1.0; \
    root.cornerRadius = 12.0; \
    panel.contentView = root; \
    self.quickNoteRoot = root; \
    ARDynamicBox *thumbFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(12, H - 50, 52, 38)]; \
    thumbFrame.bgColor = arStageBg(); \
    thumbFrame.borderColor = arCardBorder(); \
    thumbFrame.borderWidth = 1.0; \
    thumbFrame.cornerRadius = 6.0; \
    thumbFrame.wantsLayer = YES; \
    thumbFrame.layer.cornerRadius = 6.0; \
    thumbFrame.layer.masksToBounds = YES; \
    [root addSubview:thumbFrame]; \
    self.quickNoteThumbBox = thumbFrame; \
    NSImageView *thumb = [[NSImageView alloc] initWithFrame:NSMakeRect(1, 1, 50, 36)]; \
    thumb.image = img; \
    thumb.imageScaling = NSImageScaleProportionallyUpOrDown; \
    thumb.wantsLayer = YES; \
    thumb.layer.cornerRadius = 5.0; \
    thumb.layer.masksToBounds = YES; \
    [thumbFrame addSubview:thumb]; \
    self.quickNoteThumbView = thumb; \
    NSButton *thumbHit = [[NSButton alloc] initWithFrame:thumbFrame.frame]; \
    thumbHit.bordered = NO; \
    thumbHit.title = @""; \
    thumbHit.transparent = YES; \
    thumbHit.target = self; \
    thumbHit.action = @selector(quickNoteExpandCompose:); \
    thumbHit.toolTip = L(@"点击展开完整标注与放大预览 (⌘E)", @"Click to expand full markup canvas (⌘E)"); \
    [root addSubview:thumbHit]; \
    self.quickNoteThumbHit = thumbHit; \
    NSString *ctxText = [info[@"native_page_text"] length] \
        ? [NSString stringWithFormat:@"%@ · %@", info[@"application"] ?: @"", info[@"native_page_text"]] \
        : (info[@"application"] ?: L(@"桌面批注", @"Annotation")); \
    NSTextField *hdr = caption(root, ctxText, NSMakeRect(72, H - 29, W - 108, 17), 12.0, YES); \
    hdr.lineBreakMode = NSLineBreakByTruncatingTail; \
    self.quickNoteHeaderLbl = hdr; \
    ARActionButton *closeBtn = actionBtn(root, @"", NSMakeRect(W - 32, H - 31, 22, 22), \
                                         self, @selector(dismissQuickNotePopover), ARBtnGhost, @"xmark"); \
    closeBtn.keyEquivalent = @"\x1b"; \
    closeBtn.toolTip = L(@"取消 (Esc)", @"Cancel (Esc)"); \
    self.quickNoteCloseBtn = closeBtn; \
    BOOL linked = [info[@"target"] length]>0; \
    NSString *shortcut = linked ? L(@"↩ 入队继续标 · ⌘↩ 发送 · ⌘E 标注", @"↩ Queue · ⌘↩ Send · ⌘E Markup") \
                                : L(@"↩ 入队继续标 · ⌘↩ 复制 · ⌘E 标注", @"↩ Queue · ⌘↩ Copy · ⌘E Markup"); \
    NSTextField *sub = caption(root, shortcut, \
                               NSMakeRect(72, H - 46, W - 84, 15), 10.5, NO); \
    sub.textColor = NSColor.secondaryLabelColor; \
    self.quickNoteSubLbl = sub; \
    ARInputBox *fieldBox = [[ARInputBox alloc] initWithFrame:NSMakeRect(12, H - 88, W - 24, 30)]; \
    fieldBox.cornerRadius = 8.0; \
    fieldBox.focused = YES; \
    [root addSubview:fieldBox]; \
    self.quickNoteFieldBox = fieldBox; \
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(9, 5, W - 42, 20)]; \
    field.placeholderString = L(@"输入修改意见…", @"Describe the change…"); \
    field.font = [NSFont systemFontOfSize:13]; \
    field.bordered = NO; \
    field.bezeled = NO; \
    field.drawsBackground = NO; \
    field.focusRingType = NSFocusRingTypeNone; \
    field.target = self; \
    field.action = @selector(quickNoteQueueAndContinue:); \
    field.delegate = self; \
    [fieldBox addSubview:field]; \
    self.quickNoteField = field; \
    ARDynamicBox *secStrip = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(12, 46, W - 24, 28)]; \
    secStrip.cornerRadius = 7.5; \
    secStrip.borderWidth = 1.0; \
    secStrip.bgColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.11]; \
    secStrip.borderColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.34]; \
    secStrip.hidden = YES; \
    [root addSubview:secStrip]; \
    self.quickNoteSecretStrip = secStrip; \
    NSTextField *sec = caption(secStrip, @"", NSMakeRect(10, 6, W - 126, 16), 11.0, YES); \
    sec.textColor = arDynamicColor([NSColor colorWithRed:0.745 green:0.345 blue:0.025 alpha:1.0], \
                                   [NSColor colorWithRed:0.992 green:0.765 blue:0.220 alpha:1.0]); \
    sec.lineBreakMode = NSLineBreakByTruncatingTail; \
    sec.hidden = YES; \
    self.quickNoteSecretBadge = sec; \
    ARActionButton *redactBtn = actionBtn(secStrip, L(@"一键打码", @"Redact"), NSMakeRect(W - 114, 3, 84, 22), \
                                          self, @selector(quickNoteRedactSecrets:), ARBtnWarning, @"eye.slash"); \
    redactBtn.cornerRadius = 6.0; \
    redactBtn.font = [NSFont systemFontOfSize:11.0 weight:NSFontWeightSemibold]; \
    redactBtn.hidden = YES; \
    self.quickNoteRedactBtn = redactBtn; \
    ARActionButton *markupBtn = actionBtn(root, L(@"标注/打码", @"Markup"), NSMakeRect(12, 10, 96, 26), \
                                          self, @selector(quickNoteExpandCompose:), ARBtnSecondary, @"pencil.and.outline"); \
    markupBtn.keyEquivalent = @"e"; \
    markupBtn.keyEquivalentModifierMask = NSEventModifierFlagCommand; \
    markupBtn.toolTip = L(@"展开完整标注/马赛克画布 (⌘E)", @"Open full markup & redaction canvas (⌘E)"); \
    ARActionButton *sendBtn = actionBtn(root, linked ? L(@"发送", @"Send") : L(@"复制", @"Copy"), NSMakeRect(W - 86, 10, 74, 26), \
                                        self, @selector(quickNoteSendNow:), ARBtnPrimary, linked ? @"paperplane.fill" : @"doc.on.doc"); \
    sendBtn.keyEquivalent = @"\r"; \
    sendBtn.keyEquivalentModifierMask = NSEventModifierFlagCommand; \
    ARActionButton *addBtn = actionBtn(root, L(@"入队", @"Queue"), NSMakeRect(W - 162, 10, 70, 26), \
                                       self, @selector(quickNoteQueueAndContinue:), ARBtnTint, @"plus"); \
    (void)addBtn; \
    self.quickNotePanel = panel; \
    [NSApp activateIgnoringOtherApps:YES]; \
    [panel makeKeyAndOrderFront:nil]; \
    [panel makeFirstResponder:field]; \
    /* Async Vision secret scan — offer instant 1-click inline redaction without leaving popover! */ \
    NSImage *scanImg = img; \
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{ \
        NSArray<NSValue *> *hits = arDetectSecretRects(scanImg); \
        if (!hits.count) return; \
        dispatch_async(dispatch_get_main_queue(), ^{ \
            if (self.quickNoteImage != scanImg || !self.quickNoteSecretBadge) return; \
            self.quickNoteSecretRects = hits; \
            self.quickNoteSecretBadge.stringValue = arUseEnglish() \
                ? [NSString stringWithFormat:@"⚠ %@", arPlural((NSInteger)hits.count, @"possible secret", @"possible secrets")] \
                : [NSString stringWithFormat:@"⚠ 发现 %lu 处疑似密钥", (unsigned long)hits.count]; \
            self.quickNoteSecretBadge.hidden = NO; \
            self.quickNoteRedactBtn.hidden = NO; \
            [self updateQuickNoteSecretLayoutAnimated:YES]; \
        }); \
    }); \
} \
- (void)quickNoteRedactSecrets:(id)sender { \
    if (!self.quickNoteImage || !self.quickNoteSecretRects.count) return; \
    ARMarkupCanvas *cv = [[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0, 0, 320, 200)]; \
    cv.image = self.quickNoteImage; \
    NSMutableArray *masks = [NSMutableArray array]; \
    for (NSValue *val in self.quickNoteSecretRects) { \
        NSRect r = val.rectValue; \
        CGFloat x0 = MAX(0.0, r.origin.x - 0.012); \
        CGFloat y0 = MAX(0.0, r.origin.y - 0.014); \
        CGFloat x1 = MIN(1.0, NSMaxX(r) + 0.012); \
        CGFloat y1 = MIN(1.0, NSMaxY(r) + 0.014); \
        ARMarkupShape *sh = [ARMarkupShape new]; \
        sh.tool = ARMarkupToolRedact; \
        sh.startNorm = NSMakePoint(x0, y0); \
        sh.endNorm = NSMakePoint(x1, y1); \
        [cv.shapes addObject:sh]; \
        [masks addObject:@[ @(x0), @(1.0 - y1), @(x1), @(1.0 - y0) ]]; \
    } \
    NSImage *masked = [cv renderedImageMasksOnly:YES]; \
    if (!masked) return; \
    NSUInteger count = masks.count; \
    self.quickNoteImage = masked; \
    self.quickNoteInfo[@"masks"] = masks; \
    self.quickNoteThumbView.image = masked; \
    self.quickNoteSecretRects = nil; \
    self.quickNoteRedactBtn.hidden = YES; \
    self.quickNoteSecretBadge.textColor = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0], \
                                                         [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]); \
    self.quickNoteSecretBadge.stringValue = arUseEnglish() \
        ? [NSString stringWithFormat:@"✓ Redacted %@", arPlural((NSInteger)count, @"secret", @"secrets")] \
        : [NSString stringWithFormat:@"✓ 已一键打码 %lu 处敏感内容", (unsigned long)count]; \
    self.quickNoteSecretBadge.hidden = NO; \
    [self updateQuickNoteSecretLayoutAnimated:NO]; \
    arHaptic(NSHapticFeedbackPatternGeneric); \
} \
- (void)flashQuickNoteEmptyFeedback { \
    NSBeep(); \
    if (self.quickNoteFieldBox) { \
        self.quickNoteFieldBox.errorState = YES; \
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 900 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{ \
            if (self.quickNoteFieldBox) \
                self.quickNoteFieldBox.errorState = NO; \
        }); \
    } \
    self.quickNoteField.stringValue = @""; \
    self.quickNoteField.placeholderString = L(@"请先输入修改意见…", @"Please enter a note first…"); \
    [self.quickNotePanel makeFirstResponder:self.quickNoteField]; \
} \
- (NSMutableDictionary *)buildQuickNoteEntry { \
    NSString *text = [self.quickNoteField.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet]; \
    if (!text.length) { \
        [self flashQuickNoteEmptyFeedback]; \
        return nil; \
    } \
    if (!self.quickNoteImage || !self.quickNoteInfo) return nil; \
    NSData *pngData = pngFor(self.quickNoteImage); \
    if (!pngData.length) return nil; \
    NSMutableDictionary *entry = [self.quickNoteInfo mutableCopy]; \
    entry[@"text"] = arRedactedText(text); \
    entry[@"png"] = [pngData base64EncodedStringWithOptions:0]; \
    entry[@"safe_baseline_png"] = entry[@"png"]; \
    entry[@"safe_queue"] = @YES; \
    return entry; \
} \
- (void)quickNoteQueueAndContinue:(id)sender { \
    NSTextView *tv = (NSTextView *)self.quickNotePanel.firstResponder; \
    if ([tv isKindOfClass:NSTextView.class] && tv.hasMarkedText) return; \
    NSMutableDictionary *entry = [self buildQuickNoteEntry]; \
    if (!entry) return; \
    [self.queue addObject:entry]; \
    if (![self saveQueueToDisk]) { [self.queue removeLastObject]; return; } \
    [self dismissQuickNotePopover]; \
    [self updateBadgeTitle]; \
    [self layoutFloatingDock]; \
    [self syncFloatingDock]; \
    arHaptic(NSHapticFeedbackPatternGeneric); \
    [self flashDockToast:[NSString stringWithFormat:L(@"✓ 已入队 (%lu) · 继续滑页标下一处", @"✓ Queued (%lu) · Keep scrolling"), \
                          (unsigned long)[self matchingQueue:YES].count]]; \
    if (self.lastTargetApp && !self.lastTargetApp.terminated) \
        [self.lastTargetApp activateWithOptions:0]; \
} \
- (void)quickNoteSendNow:(id)sender { \
    if ([self.quickNotePanel.firstResponder isKindOfClass:NSTextView.class] && \
        [(NSTextView *)self.quickNotePanel.firstResponder hasMarkedText]) return; \
    NSMutableDictionary *entry = [self buildQuickNoteEntry]; \
    if (!entry) return; \
    [self.queue addObject:entry]; \
    if (![self saveQueueToDisk]) { [self.queue removeLastObject]; return; } \
    [self stopContinuousAnnotation:nil]; \
    [self sendQueue:nil]; \
} \
- (void)quickNoteExpandCompose:(id)sender { \
    NSImage *img = self.quickNoteImage; \
    NSMutableDictionary *info = [self.quickNoteInfo mutableCopy]; \
    NSString *typed = self.quickNoteField.stringValue ?: @""; \
    if (typed.length) info[@"_prefill_text"] = typed; \
    [self stopContinuousAnnotation:nil]; \
    if (img && info) { \
        self.busy = YES; \
        [self compose:img info:info]; \
        self.busy = NO; \
        [self updateBadgeTitle]; \
        [self syncFloatingDock]; \
    } \
} \
/* ── Passthrough Resizable Recording Region Prep ──────────────────────── */ \
- (void)startRecordingPrep:(id)sender { \
    if (self.recSession) { [self stopRecording]; return; } \
    if (self.recPrepActive) { [self cancelRecordingPrep:nil]; return; } \
    if (self.binding || self.busy || self.sending) return; \
    if (![self ensureScreenPermission]) return; \
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil]; \
    [self stopLiveSessionsTimer]; \
    [self.client orderOut:nil]; \
    NSRunningApplication *targetApp = NSWorkspace.sharedWorkspace.frontmostApplication; \
    if (!targetApp || [targetApp.bundleIdentifier isEqualToString:@"local.agentreview.desktop"]) \
        targetApp = self.lastTargetApp; \
    if (targetApp.terminated) targetApp = nil; \
    if ([self blockedCapture:targetApp.bundleIdentifier]) { \
        [self flashDockToast:L(@"此应用已禁止采集", @"Capture blocked for this app")]; \
        return; \
    } \
    self.recPrepTargetApp = targetApp; \
    NSScreen *sc = NSScreen.mainScreen ?: NSScreen.screens.firstObject; \
    for (NSScreen *s in NSScreen.screens) \
        if (NSPointInRect(NSEvent.mouseLocation, s.frame)) { sc = s; break; } \
    NSRect vis = sc.visibleFrame; \
    NSRect initApp = NSMakeRect(round(vis.origin.x + vis.size.width * 0.2), \
                                round(vis.origin.y + vis.size.height * 0.2), \
                                round(MIN(860.0, vis.size.width * 0.6)), \
                                round(MIN(560.0, vis.size.height * 0.6))); \
    if (targetApp && AXIsProcessTrusted()) { \
        AXUIElementRef appEl = AXUIElementCreateApplication(targetApp.processIdentifier); \
        id win = axAttr(appEl, kAXFocusedWindowAttribute); \
        CFRelease(appEl); \
        NSRect wq = NSZeroRect; \
        if (win && axRect((__bridge AXUIElementRef)win, &wq) && wq.size.width >= 200 && wq.size.height >= 160) { \
            CGFloat pTop = NSMaxY(NSScreen.screens.firstObject.frame); \
            NSRect wa = NSMakeRect(wq.origin.x, pTop - NSMaxY(wq), wq.size.width, wq.size.height); \
            initApp = NSInsetRect(wa, round(wa.size.width * 0.12), round(wa.size.height * 0.12)); \
        } \
    } \
    self.recPrepAppRect = initApp; \
    self.recPrepActive = YES; \
    [self buildRecordingPrepChrome]; \
    [self updateRecordingPrepLayout]; \
} \
- (void)buildRecordingPrepChrome { \
    [self teardownRecordingPrepChrome]; \
    NSWindow *frameW = [[NSWindow alloc] initWithContentRect:self.recPrepAppRect \
                                                   styleMask:NSWindowStyleMaskBorderless \
                                                     backing:NSBackingStoreBuffered \
                                                       defer:NO]; \
    frameW.level = NSFloatingWindowLevel + 1; \
    frameW.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary; \
    frameW.opaque = NO; \
    frameW.backgroundColor = NSColor.clearColor; \
    frameW.ignoresMouseEvents = YES; \
    NSView *fv = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, self.recPrepAppRect.size.width, self.recPrepAppRect.size.height)]; \
    fv.wantsLayer = YES; \
    fv.layer.borderWidth = 2.5; \
    fv.layer.borderColor = [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:0.95].CGColor; \
    fv.layer.cornerRadius = 5.0; \
    frameW.contentView = fv; \
    [frameW orderFrontRegardless]; \
    self.recPrepFrameWindow = frameW; \
    self.recPrepHandles = [NSMutableArray array]; \
    NSArray<NSNumber *> *kinds = @[@5, @6, @7, @8]; \
    __weak Desk *weakSelf = self; \
    for (NSNumber *k in kinds) { \
        NSInteger kind = k.integerValue; \
        NSPanel *hw = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 14, 14) \
                                                 styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel \
                                                   backing:NSBackingStoreBuffered \
                                                     defer:NO]; \
        hw.level = NSFloatingWindowLevel + 2; \
        hw.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary; \
        hw.opaque = NO; \
        hw.backgroundColor = NSColor.clearColor; \
        ARRecordHandleView *hv = [[ARRecordHandleView alloc] initWithFrame:NSMakeRect(0, 0, 14, 14)]; \
        hv.handleKind = kind; \
        hv.onDrag = ^(NSPoint d) { \
            Desk *s = weakSelf; \
            if (!s) return; \
            NSRect r = s.recPrepAppRect; \
            if (kind == 5 || kind == 7) { \
                CGFloat maxX = NSMaxX(r) - 60.0; \
                CGFloat nx = MIN(maxX, r.origin.x + d.x); \
                r.size.width += (r.origin.x - nx); r.origin.x = nx; \
            } \
            if (kind == 6 || kind == 8) { \
                r.size.width = MAX(60.0, r.size.width + d.x); \
            } \
            if (kind == 7 || kind == 8) { \
                CGFloat maxY = NSMaxY(r) - 60.0; \
                CGFloat ny = MIN(maxY, r.origin.y + d.y); \
                r.size.height += (r.origin.y - ny); r.origin.y = ny; \
            } \
            if (kind == 5 || kind == 6) { \
                r.size.height = MAX(60.0, r.size.height + d.y); \
            } \
            s.recPrepAppRect = arClampRectToDisplay(r); \
            [s updateRecordingPrepLayout]; \
        }; \
        hw.contentView = hv; \
        [hw orderFrontRegardless]; \
        [self.recPrepHandles addObject:hw]; \
    } \
    /* Draggable top-edge grip strip lets users reposition the entire box smoothly. */ \
    NSPanel *moveStrip = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 120, 12) \
                                                    styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel \
                                                      backing:NSBackingStoreBuffered \
                                                        defer:NO]; \
    moveStrip.level = NSFloatingWindowLevel + 2; \
    moveStrip.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary; \
    moveStrip.opaque = NO; \
    moveStrip.backgroundColor = NSColor.clearColor; \
    ARRecordHandleView *mv = [[ARRecordHandleView alloc] initWithFrame:NSMakeRect(0, 0, 120, 12)]; \
    mv.handleKind = 0; \
    mv.toolTip = L(@"拖动移动录制框位置", @"Drag to move recording frame"); \
    mv.onDrag = ^(NSPoint d) { \
        Desk *s = weakSelf; \
        if (!s) return; \
        NSRect r = s.recPrepAppRect; \
        r.origin.x += d.x; r.origin.y += d.y; \
        s.recPrepAppRect = arClampRectToDisplay(r); \
        [s updateRecordingPrepLayout]; \
    }; \
    moveStrip.contentView = mv; \
    [moveStrip orderFrontRegardless]; \
    self.recPrepMoveStrip = moveStrip; \
    NSPanel *bar = [[NSPanel alloc] initWithContentRect:NSMakeRect(0, 0, 380, 36) \
                                              styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel \
                                                backing:NSBackingStoreBuffered \
                                                  defer:NO]; \
    bar.level = NSFloatingWindowLevel + 2; \
    bar.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary; \
    bar.opaque = NO; \
    bar.backgroundColor = NSColor.clearColor; \
    ARDockCapsuleView *cap = [[ARDockCapsuleView alloc] initWithFrame:NSMakeRect(0, 0, 380, 36)]; \
    bar.contentView = cap; \
    NSTextField *dimLbl = [NSTextField labelWithString:@"420 × 260"]; \
    dimLbl.font = [NSFont monospacedDigitSystemFontOfSize:11.0 weight:NSFontWeightMedium]; \
    dimLbl.textColor = [NSColor colorWithWhite:0.72 alpha:1.0]; \
    dimLbl.alignment = NSTextAlignmentCenter; \
    self.recPrepDimLabel = dimLbl; \
    DockPillButton *startBtn = makeDockButton(L(@"开始录制", @"Start Rec"), self, @selector(confirmStartRecordingPrep:), \
                                              [NSColor colorWithRed:0.863 green:0.149 blue:0.149 alpha:1.0], \
                                              [NSColor colorWithRed:0.725 green:0.110 blue:0.110 alpha:1.0], NSColor.whiteColor); \
    startBtn.symbolName = @"record.circle.fill"; \
    DockPillButton *winBtn = makeDockButton(L(@"整窗", @"Window"), self, @selector(snapRecordingPrepToWindow:), \
                                            [NSColor colorWithWhite:1 alpha:0.09], [NSColor colorWithWhite:1 alpha:0.18], NSColor.whiteColor); \
    winBtn.symbolName = @"macwindow"; \
    DockPillButton *cancelBtn = makeDockButton(@"", self, @selector(cancelRecordingPrep:), \
                                               NSColor.clearColor, [NSColor colorWithWhite:1 alpha:0.16], \
                                               [NSColor colorWithWhite:0.84 alpha:1.0]); \
    cancelBtn.symbolName = @"xmark"; \
    cancelBtn.toolTip = L(@"取消录制 (Esc)", @"Cancel recording (Esc)"); \
    CGFloat x = 8.0; \
    CGFloat sw = [startBtn fittingWidth]; startBtn.frame = NSMakeRect(x, 5, sw, 26); x += sw + 5; \
    CGFloat ww = [winBtn fittingWidth]; winBtn.frame = NSMakeRect(x, 5, ww, 26); x += ww + 8; \
    dimLbl.frame = NSMakeRect(x, 10, 74, 16); x += 78; \
    ARDynamicBox *vdiv = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(x, 10, 1, 16)]; \
    vdiv.bgColor = [NSColor colorWithWhite:1.0 alpha:0.14]; \
    x += 6; \
    cancelBtn.frame = NSMakeRect(x, 5, 26, 26); x += 32; \
    [bar setContentSize:NSMakeSize(x, 36)]; \
    cap.frame = NSMakeRect(0, 0, x, 36); \
    [cap addSubview:startBtn]; [cap addSubview:winBtn]; [cap addSubview:dimLbl]; [cap addSubview:vdiv]; [cap addSubview:cancelBtn]; \
    [bar orderFrontRegardless]; \
    self.recPrepBar = bar; \
    self.recPrepKeyMonitor = [NSEvent addGlobalMonitorForEventsMatchingMask:NSEventMaskKeyDown handler:^(NSEvent *ev) { \
        Desk *s = weakSelf; \
        if (!s || !s.recPrepActive) return; \
        if (ev.keyCode == kVK_Escape) dispatch_async(dispatch_get_main_queue(), ^{ [s cancelRecordingPrep:nil]; }); \
    }]; \
} \
- (void)updateRecordingPrepLayout { \
    NSRect r = arClampRectToDisplay(self.recPrepAppRect); \
    self.recPrepAppRect = r; \
    [self.recPrepFrameWindow setFrame:r display:YES]; \
    self.recPrepFrameWindow.contentView.frame = NSMakeRect(0, 0, r.size.width, r.size.height); \
    NSPoint corners[4] = { \
        NSMakePoint(NSMinX(r) - 7, NSMaxY(r) - 7), \
        NSMakePoint(NSMaxX(r) - 7, NSMaxY(r) - 7), \
        NSMakePoint(NSMinX(r) - 7, NSMinY(r) - 7), \
        NSMakePoint(NSMaxX(r) - 7, NSMinY(r) - 7), \
    }; \
    for (NSUInteger i = 0; i < MIN(4, self.recPrepHandles.count); i++) \
        [self.recPrepHandles[i] setFrameOrigin:corners[i]]; \
    if (self.recPrepMoveStrip) { \
        CGFloat mw = MAX(48.0, MIN(r.size.width - 24.0, 140.0)); \
        NSRect mf = NSMakeRect(round(NSMidX(r) - mw * 0.5), NSMaxY(r) - 5.0, mw, 10.0); \
        [self.recPrepMoveStrip setFrame:mf display:YES]; \
        self.recPrepMoveStrip.contentView.frame = NSMakeRect(0, 0, mf.size.width, mf.size.height); \
        [self.recPrepMoveStrip invalidateCursorRectsForView:self.recPrepMoveStrip.contentView]; \
    } \
    if (self.recPrepDimLabel) { \
        self.recPrepDimLabel.stringValue = [NSString stringWithFormat:@"%d × %d", \
            (int)round(r.size.width), (int)round(r.size.height)]; \
    } \
    if (self.recPrepBar) { \
        CGFloat bw = self.recPrepBar.frame.size.width; \
        CGFloat bx = round(NSMidX(r) - bw * 0.5); \
        CGFloat by = NSMinY(r) - 44.0; \
        NSScreen *sc = NSScreen.mainScreen ?: NSScreen.screens.firstObject; \
        for (NSScreen *s in NSScreen.screens) if (NSIntersectsRect(s.frame, r)) { sc = s; break; } \
        if (sc) { \
            NSRect vis = sc.visibleFrame; \
            bx = MAX(vis.origin.x + 8.0, MIN(bx, NSMaxX(vis) - bw - 8.0)); \
            if (by < vis.origin.y + 8.0) by = MIN(NSMaxY(vis) - 44.0, NSMaxY(r) + 8.0); \
        } \
        [self.recPrepBar setFrameOrigin:NSMakePoint(bx, by)]; \
    } \
} \
- (void)teardownRecordingPrepChrome { \
    if (self.recPrepKeyMonitor) { [NSEvent removeMonitor:self.recPrepKeyMonitor]; self.recPrepKeyMonitor = nil; } \
    [self.recPrepFrameWindow orderOut:nil]; self.recPrepFrameWindow = nil; \
    for (NSWindow *hw in self.recPrepHandles) [hw orderOut:nil]; \
    self.recPrepHandles = nil; \
    [self.recPrepMoveStrip orderOut:nil]; self.recPrepMoveStrip = nil; \
    [self.recPrepBar orderOut:nil]; self.recPrepBar = nil; \
    self.recPrepDimLabel = nil; \
} \
- (void)snapRecordingPrepToWindow:(id)sender { \
    NSRunningApplication *app = self.recPrepTargetApp ?: NSWorkspace.sharedWorkspace.frontmostApplication; \
    if (!app || !AXIsProcessTrusted()) return; \
    AXUIElementRef appEl = AXUIElementCreateApplication(app.processIdentifier); \
    id win = axAttr(appEl, kAXFocusedWindowAttribute); \
    CFRelease(appEl); \
    NSRect wq = NSZeroRect; \
    if (win && axRect((__bridge AXUIElementRef)win, &wq) && wq.size.width >= 60 && wq.size.height >= 60) { \
        CGFloat pTop = NSMaxY(NSScreen.screens.firstObject.frame); \
        self.recPrepAppRect = NSMakeRect(wq.origin.x, pTop - NSMaxY(wq), wq.size.width, wq.size.height); \
        [self updateRecordingPrepLayout]; \
    } \
} \
- (void)cancelRecordingPrep:(id)sender { \
    self.recPrepActive = NO; \
    [self teardownRecordingPrepChrome]; \
    [self syncFloatingDock]; \
} \
- (void)confirmStartRecordingPrep:(id)sender { \
    if (!self.recPrepActive) return; \
    NSRect appR = NSIntegralRect(self.recPrepAppRect); \
    NSRunningApplication *targetApp = self.recPrepTargetApp; \
    self.recPrepActive = NO; \
    [self teardownRecordingPrepChrome]; \
    if (appR.size.width < 20 || appR.size.height < 20) return; \
    CGFloat pTop = NSMaxY(NSScreen.screens.firstObject.frame); \
    NSRect qRect = NSMakeRect(appR.origin.x, pTop - NSMaxY(appR), appR.size.width, appR.size.height); \
    NSScreen *best = NSScreen.mainScreen ?: NSScreen.screens.firstObject; \
    for (NSScreen *s in NSScreen.screens) \
        if (NSIntersectsRect(s.frame, appR)) { best = s; break; } \
    CGDirectDisplayID displayID = [best.deviceDescription[@"NSScreenNumber"] unsignedIntValue] ?: CGMainDisplayID(); \
    NSRect localCrop = NSMakeRect(appR.origin.x - best.frame.origin.x, \
                                  appR.origin.y - best.frame.origin.y, \
                                  appR.size.width, appR.size.height); \
    NSMutableDictionary *info = contextForApp(targetApp); \
    info[@"screen_rect"] = @[ @(qRect.origin.x), @(qRect.origin.y), @(qRect.size.width), @(qRect.size.height) ]; \
    NSString *path = [supportDir() stringByAppendingPathComponent:[NSUUID.UUID.UUIDString stringByAppendingString:@".mov"]]; \
    AVCaptureSession *session = [AVCaptureSession new]; \
    AVCaptureScreenInput *input = [[AVCaptureScreenInput alloc] initWithDisplayID:displayID]; \
    input.cropRect = NSRectToCGRect(localCrop); \
    input.capturesCursor = YES; \
    input.capturesMouseClicks = YES; \
    input.minFrameDuration = CMTimeMake(1, 20); \
    AVCaptureMovieFileOutput *output = [AVCaptureMovieFileOutput new]; \
    output.maxRecordedDuration = CMTimeMakeWithSeconds(60, 1); \
    if (input && [session canAddInput:input] && [session canAddOutput:output]) { \
        [session addInput:input]; \
        [session addOutput:output]; \
        [session startRunning]; \
        self.recSession = session; \
        self.recOutput = output; \
        self.recPath = path; \
        self.recInfo = info; \
        self.recStartDate = [NSDate date]; \
        [self showRecordBorderForQuartzRect:qRect]; \
        [output startRecordingToOutputFileURL:[NSURL fileURLWithPath:path] recordingDelegate:self]; \
        self.recTimer = [NSTimer scheduledTimerWithTimeInterval:0.5 target:self selector:@selector(tickRecording) userInfo:nil repeats:YES]; \
        [self updateBadgeTitle]; \
        [self syncFloatingDock]; \
        if (targetApp && !targetApp.terminated) [targetApp activateWithOptions:0]; \
    } else { \
        alert(L(@"无法开始录屏", @"Could not start recording"), L(@"请检查屏幕录制权限后重试。", @"Check Screen Recording permission and retry.")); \
    } \
}
