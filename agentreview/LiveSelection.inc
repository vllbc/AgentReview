// Included inside Desk, after the shared frozen-mode AX and Vision hit tests.
// All selection state lives on the main thread. Only immutable snapshots go to workers.
static BOOL arLiveChrome(NSRect window, NSPoint point) {
    return NSPointInRect(point,window) &&
           (point.y <= NSMinY(window)+64 || point.x >= NSMaxX(window)-20);
}

// Some readers expose a page but no AXFocusedWindow. Limit Vision to the
// visible application under the cursor, never expand to a whole display.
static NSRect arLiveWindowAt(NSArray *windows,pid_t pid,NSPoint point) {
    for (NSDictionary *win in windows) {
        if ([win[(id)kCGWindowLayer] integerValue]!=0 ||
            [win[(id)kCGWindowOwnerPID] intValue]==getpid()) continue;
        NSDictionary *bounds=win[(id)kCGWindowBounds];
        CGRect rect;
        if (!bounds || !CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)bounds,&rect)
            || !CGRectContainsPoint(rect,point)) continue;
        return [win[(id)kCGWindowOwnerPID] intValue]==pid ? rect : NSZeroRect;
    }
    return NSZeroRect;
}

// Rank the boxes under the pointer before growing the hit area. In dense
// columns a nearby short line must never beat the line directly under the cursor.
typedef struct {
    __unsafe_unretained NSDictionary *node;
    NSRect rect;
    CGFloat area, score;
} ARSelectionHit;

static BOOL arActionRole(NSString *role) {
    static NSSet *controls;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        controls=[NSSet setWithArray:@[@"AXButton",@"AXLink",@"AXMenuItem",@"AXCheckBox",
            @"AXRadioButton",@"AXPopUpButton",@"AXComboBox",@"AXSwitch",@"AXTextField",
            @"AXSlider",@"AXTab",@"AXDisclosureTriangle",@"AXIncrementor"]];
    });
    return role && [controls containsObject:role];
}

static BOOL arSameSelectionRect(NSRect a,NSRect b) {
    CGFloat common = NSWidth(NSIntersectionRect(a,b))*NSHeight(NSIntersectionRect(a,b));
    return common > .86 * MAX(NSWidth(a)*NSHeight(a),NSWidth(b)*NSHeight(b)) ||
        (fabs(NSMinX(a)-NSMinX(b))<=2 && fabs(NSMinY(a)-NSMinY(b))<=2 &&
         fabs(NSMaxX(a)-NSMaxX(b))<=2 && fabs(NSMaxY(a)-NSMaxY(b))<=2);
}

static NSArray *arLiveCandidates(NSArray *ax, NSArray *visual, NSPoint point, NSRect viewport, BOOL canvas) {
    BOOL clipped = !NSIsEmptyRect(viewport);
    if (clipped && !NSPointInRect(point,viewport)) return @[];
    ARSelectionHit best[16];
    NSUInteger count=0;
    BOOL direct=NO;
    NSDictionary *background=nil;
    CGFloat pageArea=NSWidth(viewport)*NSHeight(viewport);
    for (int pass=0;pass<2;pass++) {
        for (NSDictionary *node in (pass ? visual : ax)) {
            NSRect original=[node[@"rect"] rectValue];
            BOOL inside=NSPointInRect(point,original);
            if (!inside && (direct || !NSPointInRect(point,NSInsetRect(original,-3,-3)))) continue;
            NSRect rect=NSIntegralRect(original);
            if (clipped) rect=NSIntersectionRect(rect,viewport);
            CGFloat w=NSWidth(rect),h=NSHeight(rect),area=w*h;
            if (w<6 || h<6 || (clipped && area>pageArea*.85)) continue;
            NSString *role=node[@"meta"][@"role"];
            // A slide or sheet on a canvas is useful as a Tab parent. Let the
            // user start a manual selection on its blank parts without a flash
            // of the whole page. Keep the content of an otherwise single image.
            if (pass && clipped && visual.count>1 &&
                (area>pageArea*.42 || (w>NSWidth(viewport)*.65 && h>NSHeight(viewport)*.4)) &&
                ([role isEqual:@"VisualRegion"] || [role isEqual:@"SlideShape"])) {
                if (inside && NSContainsRect(viewport,original) &&
                    (!background || area<NSWidth([background[@"rect"] rectValue])*NSHeight([background[@"rect"] rectValue])))
                    background=node;
                continue;
            }
            if (inside && !direct) { direct=YES; count=0; }
            BOOL action=!pass && arActionRole(role) && area<60000;
            BOOL line=[role isEqual:@"SlideText"] || [role isEqual:@"AXStaticText"];
            CGFloat score=log2(area);
            if (action) score-=4.0;
            if ([role isEqual:@"VisualMarker"]) score-=1.5;
            if ([role isEqual:@"VisualLabel"]) score+=1.0;
            if ([role isEqual:@"SlideShape"]) score+=1.3;
            if ([role isEqual:@"InkLine"]) score=log2(h*h*6)+5*fabs(NSMidY(rect)-point.y)/h+.18;
            if ([role isEqual:@"VisualRegion"] && w<=2.4*h && h<=32) score+=1.25;
            if (line) {
                // Overlapping OCR padding can still leave two directly hit lines.
                score=log2(h*h*6)+5*fabs(NSMidY(rect)-point.y)/h;
                if (!pass) score-=.35;
            }
            if (!pass && ([role isEqual:@"AXGroup"] || [role isEqual:@"AXLayoutArea"] ||
                          (canvas && [role isEqual:@"AXImage"]))) score+=1.5;
            if (!inside) {
                CGFloat dx=MAX(0,MAX(NSMinX(rect)-point.x,point.x-NSMaxX(rect)));
                CGFloat dy=MAX(0,MAX(NSMinY(rect)-point.y,point.y-NSMaxY(rect)));
                score+=4*hypot(dx,dy);
            }
            NSUInteger slot=0;
            while (slot<count && best[slot].score<=score) slot++;
            if (slot>=16) continue;
            if (count<16) count++;
            for (NSUInteger j=count-1;j>slot;j--) best[j]=best[j-1];
            best[slot]=(ARSelectionHit){node,rect,area,score};
        }
    }
    if (!count) return @[];
    NSMutableArray *result=[NSMutableArray arrayWithCapacity:MIN(count,7)];
    NSRect previous=NSZeroRect;
    for (NSUInteger i=0;i<count && result.count<7;i++) {
        NSRect rect=best[i].rect;
        // Tab walks outwards to containing boxes, never sideways into a sibling.
        if (result.count) {
            NSRect overlap=NSIntersectionRect(rect,previous);
            CGFloat area=NSWidth(previous)*NSHeight(previous);
            if (best[i].area<=area || NSWidth(overlap)*NSHeight(overlap)<area*.78 ||
                arSameSelectionRect(rect,previous)) continue;
        }
        NSDictionary *node=best[i].node;
        NSRect original=[node[@"rect"] rectValue];
        if (NSEqualRects(rect,original)) [result addObject:node];
        else {
            NSMutableDictionary *item=[node mutableCopy];
            item[@"rect"]=[NSValue valueWithRect:rect];
            if (clipped && !NSContainsRect(viewport,original))
                [item removeObjectsForKeys:@[@"meta",@"text",@"label",@"url"]];
            [result addObject:item];
        }
        previous=rect;
    }
    if (background && result.count && result.count<7) {
        NSRect r=[background[@"rect"] rectValue];
        if (NSContainsRect(r,previous) && !arSameSelectionRect(r,previous))
            [result addObject:background];
    }
    return result;
}

- (void)paintLiveSelection {
    NSDictionary *item = self.liveDepth < self.liveCandidates.count ? self.liveCandidates[self.liveDepth] : nil;
    NSRect r = item ? [item[@"rect"] rectValue] : NSZeroRect;
    CGFloat top = NSMaxY(NSScreen.screens.firstObject.frame);
    r.origin.y = top - NSMaxY(r);
    NSString *label = nil;
    if (item) {
        NSString *role = item[@"meta"][@"role"];
        NSString *type = [role isEqual:@"SlideText"] ? L(@"文本行",@"Text line") :
            [role isEqual:@"VisualMarker"] ? L(@"图标",@"Icon") :
            [role isEqual:@"SlideTextBlock"] ? L(@"段落",@"Paragraph") :
            ([role isEqual:@"VisualLabel"] || [role isEqual:@"InkLine"]) ? L(@"文字区域",@"Label") :
            ([role isEqual:@"SlideShape"] || [role isEqual:@"VisualRegion"]) ? L(@"图形",@"Shape") :
            (role.length ? friendlyRole(role) : L(@"元素",@"Element"));
        label = self.liveCandidates.count>1 ? [NSString stringWithFormat:@"%@  %lu/%lu · Tab",
            type,(unsigned long)self.liveDepth+1,(unsigned long)self.liveCandidates.count] : type;
    }
    for (ARLiveOverlayView *view in self.liveOverlayViews) {
        NSRect local = item ? NSIntersectionRect([view.window convertRectFromScreen:r],view.bounds) : NSZeroRect;
        if (NSEqualRects(local,view.hoverRect) && (label==view.hoverLabel || [label isEqual:view.hoverLabel])) continue;
        view.hoverRect = local;
        view.hoverLabel = label;
        [view setNeedsDisplay:YES];
    }
}

- (void)invalidateLiveSelection {
    self.liveEpoch++;
    self.liveCandidates = nil;
    self.liveDepth = 0;
    self.liveVisuals = nil;
    self.liveClick = nil;
    self.liveProbeTime = 0;
    self.liveResumeAt = CACurrentMediaTime()+.18;
    [self paintLiveSelection];
}

- (NSRunningApplication *)liveTarget {
    NSRunningApplication *app = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (app.processIdentifier==getpid()) app = self.lastTargetApp;
    return app.terminated ? nil : app;
}

- (void)tickLiveSelection {
    if (!self.continuousAnnotating || self.quickNotePanel.isVisible || self.liveDragging || self.liveCapturing) return;
    CFTimeInterval now = CACurrentMediaTime();
    if (now < self.liveResumeAt) return;
    NSRunningApplication *app = [self liveTarget];
    NSPoint mouse = NSEvent.mouseLocation;
    CGFloat top = NSMaxY(NSScreen.screens.firstObject.frame);
    NSPoint point = self.liveClick ? self.liveClick.pointValue : NSMakePoint(mouse.x,top-mouse.y);
    if (!app || [self blockedCapture:app.bundleIdentifier] || (!self.liveClick && [self pointInOwnPanels:mouse])) {
        if (self.liveCandidates || self.liveVisuals || self.liveClick || self.liveProbeBusy) [self invalidateLiveSelection];
        return;
    }
    if (app.processIdentifier != self.livePID) {
        [self invalidateLiveSelection];
        self.livePID = app.processIdentifier;
        self.liveWindow = NSZeroRect;
    }
    BOOL moved = !NSEqualPoints(self.livePoint,point);
    if (moved && !self.liveClick) {
        // Keep the floating hint pill on whichever display the cursor is currently on (dual-monitor UX).
        for (NSUInteger i = 0; i < self.liveOverlayWindows.count && i < self.liveOverlayViews.count; i++) {
            NSWindow *ow = self.liveOverlayWindows[i];
            ARLiveOverlayView *ov = self.liveOverlayViews[i];
            BOOL wantHint = NSPointInRect(mouse, ow.frame);
            if (ov.showHint != wantHint) {
                ov.showHint = wantHint;
                [ov setNeedsDisplay:YES];
            }
        }
        // Hit-test a cached PDF page immediately, even while AX is busy.
        BOOL usePage = now-self.liveVisualTime<2 && self.liveVisuals.count &&
            NSPointInRect(point,self.liveViewport) && !arLiveChrome(self.liveWindow,point);
        if (usePage || (self.liveCandidates.count &&
            !NSPointInRect(point,[self.liveCandidates[self.liveDepth][@"rect"] rectValue]))) {
            NSArray *hits = usePage ? arLiveCandidates(nil,self.liveVisuals,point,self.liveViewport,YES) : nil;
            if (![hits.firstObject isEqual:self.liveCandidates.firstObject]) {
                self.liveCandidates=hits;
                self.liveDepth=0;
                [self paintLiveSelection];
            }
        }
    }
    if (self.liveProbeBusy) return;
    // Drop idle polling to ~0% CPU when pointer is stationary and we already have a result.
    if (!self.liveClick && !moved && (self.liveCandidates.count || self.liveVisuals.count || now-self.liveProbeTime < 1.2)) return;
    NSRect display = NSZeroRect;
    for (NSScreen *screen in NSScreen.screens) {
        NSRect frame = screen.frame;
        frame.origin.y = top-NSMaxY(frame);
        if (NSPointInRect(point,frame)) { display=frame; break; }
    }
    if (NSIsEmptyRect(display)) { [self invalidateLiveSelection]; return; }
    self.livePoint = point;
    self.liveProbeTime = now;
    self.liveProbeBusy = YES;
    NSUInteger epoch = self.liveEpoch;
    pid_t pid = self.livePID;
    BOOL canvas = isCanvasSlideApp(app.bundleIdentifier);
    BOOL web = isWebCapableBundle(app.bundleIdentifier);
    if (!self.liveClick && canvas && moved && now-self.liveVisualTime<2 &&
        self.liveVisuals.count && NSPointInRect(point,self.liveViewport) && self.liveCandidates.count) {
        self.liveProbeBusy=NO;
        return;
    }
    NSArray *cache = now-self.liveVisualTime < 2 ? self.liveVisuals : nil;
    NSRect cachedFrame = self.liveViewport;
    dispatch_async(self.hoverAxQueue, ^{
        AXUIElementRef ax = AXUIElementCreateApplication(pid);
        AXUIElementSetMessagingTimeout(ax,.08);
        // Ordinary AX is much faster. Enhanced Chrome accessibility is only
        // enabled for the occasional miss, then immediately restored.
        BOOL enhanced = NO;
        id win = axAttr(ax,kAXFocusedWindowAttribute);
        NSRect frame = NSZeroRect;
        if (win) axRect((__bridge AXUIElementRef)win,&frame);
        if (!NSPointInRect(point,frame)) frame=arLiveWindowAt(arVisibleWindows(),pid,point);
        NSRect viewport = NSIntersectionRect(display,frame);
        BOOL inside = NSPointInRect(point,viewport) && !arLiveChrome(frame,point);
        NSArray *nodes = inside ? inspectElementChainAt(ax,point,frame) : nil;
        if (inside && web && !nodes.count) {
            enhanced = AXUIElementSetAttributeValue(ax,CFSTR("AXEnhancedUserInterface"),
                                                     kCFBooleanTrue)==kAXErrorSuccess;
            if (enhanced) nodes = inspectElementChainAt(ax,point,frame);
        }
        if (enhanced)
            AXUIElementSetAttributeValue(ax,CFSTR("AXEnhancedUserInterface"),kCFBooleanFalse);
        CFRelease(ax);
        NSArray *visual = NSEqualRects(cachedFrame,viewport) ? cache : nil;
        NSRect first = nodes.count ? [nodes.firstObject[@"rect"] rectValue] : NSZeroRect;
        BOOL scan = inside && !visual && (canvas || !nodes.count || NSWidth(first)*NSHeight(first)>26000);
        if (scan && CGPreflightScreenCaptureAccess()) {
            CGImageRef image = captureGlobalQuartzRectSCK(viewport);
            if (image) {
                NSRect appFrame = viewport;
                appFrame.origin.y = top-NSMaxY(viewport);
                visual = arBuildVisualElements(image,appFrame,top,viewport,YES);
                CGImageRelease(image);
            }
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            self.liveProbeBusy = NO;
            if (epoch!=self.liveEpoch || !self.continuousAnnotating || self.liveDragging ||
                self.liveCapturing || self.quickNotePanel.isVisible || [self liveTarget].processIdentifier!=pid) return;
            self.liveWindow = frame;
            self.liveViewport = viewport;
            self.liveVisuals = visual;
            if (scan) self.liveVisualTime = CACurrentMediaTime();
            NSPoint current = self.liveClick ? self.liveClick.pointValue : NSEvent.mouseLocation;
            if (!self.liveClick) current.y = top-current.y;
            if (!NSEqualPoints(current,point)) {
                // A slow accessibility response is still usable inside the same
                // leaf, but must never select the old point on a pending click.
                if (self.liveClick || !nodes.count || !NSPointInRect(current,first)) {
                    [self tickLiveSelection];
                    return;
                }
            }
            NSArray *choices = inside ? arLiveCandidates(nodes,visual,current,viewport,canvas) : @[];
            if (self.liveClick) {
                self.liveClick = nil;
                if (choices.count) [self captureLiveRegionAndShowQuickPopover:[choices[0][@"rect"] rectValue] element:choices[0]];
                else [self flashDockToast:L(@"未识别到元素，请拖拽框选",@"Drag to select a region")];
                return;
            }
            if (self.liveDepth>=choices.count || ![choices isEqual:self.liveCandidates]) self.liveDepth=0;
            self.liveCandidates = choices;
            [self paintLiveSelection];
        });
    });
}
