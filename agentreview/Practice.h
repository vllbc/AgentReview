// An in-memory example. It never reads a screen, active document or conversation.
static NSString *arCaptureShortcut(void) {
    uint32_t key, mods;
    arLoadHotkey(ARHotkeyAnnotateKey,kVK_ANSI_A,optionKey|shiftKey,&key,&mods);
    return arHotkeySummary(key,mods);
}

static NSRect arPracticeButton(void) { return NSMakeRect(392,43,124,40); }

static NSImage *arPracticeSample(void) {
    NSInteger pxW = 2176, pxH = 504;
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc]
        initWithBitmapDataPlanes:NULL
                      pixelsWide:pxW
                      pixelsHigh:pxH
                   bitsPerSample:8
                 samplesPerPixel:4
                        hasAlpha:YES
                        isPlanar:NO
                  colorSpaceName:NSCalibratedRGBColorSpace
                     bytesPerRow:0
                    bitsPerPixel:0];
    rep.size = NSMakeSize(544, 126);
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext *ctx = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    NSGraphicsContext.currentContext = ctx;
    NSRect r = NSMakeRect(0, 0, 544, 126);
    [arCardBg() setFill];
    NSRectFill(r);
    NSBezierPath *icon=[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(24,33,60,60) xRadius:14 yRadius:14];
    [[arAccentBlue() colorWithAlphaComponent:0.10] setFill];
    [icon fill];
    [arAccentBlue() setFill];
    for (NSInteger k=0;k<3;k++) {
        NSRect bar=NSMakeRect(38+12*k,48,8,15+8*k);
        [[NSBezierPath bezierPathWithRoundedRect:bar xRadius:3 yRadius:3] fill];
    }
    [L(@"项目周报",@"Weekly report") drawAtPoint:NSMakePoint(104,65) withAttributes:@{
        NSFontAttributeName:[NSFont systemFontOfSize:20 weight:NSFontWeightBold],
        NSForegroundColorAttributeName:NSColor.labelColor}];
    [L(@"8 项修改已完成，2 项待确认",@"8 changes done, 2 pending review") drawAtPoint:NSMakePoint(104,40) withAttributes:@{
        NSFontAttributeName:[NSFont systemFontOfSize:13],
        NSForegroundColorAttributeName:NSColor.secondaryLabelColor}];
    NSRect button=arPracticeButton();
    NSGradient *bg = [[NSGradient alloc] initWithStartingColor:arAccentBlueTop() endingColor:arAccentBlueBottom()];
    [bg drawInBezierPath:[NSBezierPath bezierPathWithRoundedRect:button xRadius:10 yRadius:10] angle:-90.0];
    NSString *label=L(@"打开",@"Open");
    NSDictionary *attrs=@{NSFontAttributeName:[NSFont systemFontOfSize:15 weight:NSFontWeightSemibold],
                          NSForegroundColorAttributeName:NSColor.whiteColor};
    NSSize size=[label sizeWithAttributes:attrs];
    [label drawAtPoint:NSMakePoint(NSMidX(button)-size.width/2,NSMidY(button)-size.height/2) withAttributes:attrs];
    [NSGraphicsContext restoreGraphicsState];
    NSImage *img = [[NSImage alloc] initWithSize:NSMakeSize(544, 126)];
    [img addRepresentation:rep];
    return img;
}

@interface ARPracticeSelection : NSView
@property(strong) NSImage *sample;
@property NSPoint origin;
@property NSRect selection;
@property BOOL tracking;
@end
@implementation ARPracticeSelection
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }
- (void)resetCursorRects { [self addCursorRect:self.bounds cursor:NSCursor.crosshairCursor]; }
- (void)drawRect:(NSRect)dirty {
    NSBezierPath *edge=[NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds,0.5,0.5) xRadius:12 yRadius:12];
    [edge addClip];
    [self.sample drawInRect:self.bounds];
    [arCardBorder() setStroke];
    [edge stroke];
    if (NSIsEmptyRect(self.selection)) return;
    NSBezierPath *focus=[NSBezierPath bezierPathWithRect:self.selection];
    [[arAccentBlue() colorWithAlphaComponent:0.12] setFill];
    [focus fill];
    [arAccentBlue() setStroke];
    focus.lineWidth=2;
    [focus stroke];
}
- (NSRect)selectedRect:(NSEvent *)event {
    NSPoint end=[self convertPoint:event.locationInWindow fromView:nil];
    NSRect box=NSIntersectionRect(self.bounds,NSMakeRect(MIN(end.x,self.origin.x),MIN(end.y,self.origin.y),
                          fabs(end.x-self.origin.x),fabs(end.y-self.origin.y)));
    if (box.size.width>=10 && box.size.height>=10) return NSIntegralRect(box);
    if (!NSPointInRect(end,self.bounds)) return NSZeroRect;
    if (NSPointInRect(end,NSInsetRect(arPracticeButton(),-16,-16)))
        return NSInsetRect(arPracticeButton(),-14,-14);
    if (end.x<96) return NSMakeRect(14,22,80,82);
    return end.y>=63 ? NSMakeRect(96,60,220,40) : NSMakeRect(96,29,270,34);
}
- (void)mouseDown:(NSEvent *)event {
    self.origin=[self convertPoint:event.locationInWindow fromView:nil];
    self.tracking=YES;
    self.selection=[self selectedRect:event];
    self.needsDisplay=YES;
}
- (void)mouseDragged:(NSEvent *)event {
    if (!self.tracking) return;
    self.selection=[self selectedRect:event];
    self.needsDisplay=YES;
}
- (void)mouseUp:(NSEvent *)event {
    if (!self.tracking) return;
    self.tracking=NO;
    self.selection=[self selectedRect:event];
    self.needsDisplay=YES;
    if (!NSIsEmptyRect(self.selection)) [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
}
@end

static ComposePanel *arPracticeWindow(CGFloat height,NSString *title,NSString *hint) {
    NSRect rect=NSMakeRect(0,0,592,height);
    ComposePanel *panel=[[ComposePanel alloc] initWithContentRect:rect
        styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskFullSizeContentView
        backing:NSBackingStoreBuffered defer:NO];
    panel.titleVisibility=NSWindowTitleHidden;
    panel.titlebarAppearsTransparent=YES;
    panel.movableByWindowBackground=YES;
    panel.level=NSFloatingWindowLevel;
    ARDynamicBox *bg=[[ARDynamicBox alloc] initWithFrame:rect];
    bg.bgColor=arCanvasBg();
    panel.contentView=bg;
    caption(bg,title,NSMakeRect(24,height-48,412,24),18,YES);
    caption(bg,hint,NSMakeRect(24,height-71,546,20),13,NO);
    pillBadge(bg,L(@"仅本机练习",@"Local practice"),NSMakeRect(452,height-48,116,23),
              arAccentBlue(),[arAccentBlue() colorWithAlphaComponent:0.10]);
    return panel;
}
