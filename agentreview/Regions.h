// Shared rectangular masks for recordings and visual comparisons.
// Stored coordinates are fractions [left, top, right, bottom] of the media,
// excluding any letterboxing. Selection works by drag, two clicks or keyboard.
@interface ARRegions : NSView
@property(strong) NSMutableArray<NSArray<NSNumber *> *> *regions;
@property(weak) AVPlayerLayer *playerLayer;
@property NSSize mediaSize;
@property NSPoint anchor, cursor;
@property BOOL selecting, finishOnUp, keyboardCursor, diffMode;
@property(copy) void (^onChange)(void);
- (void)undoRegion:(id)sender;
- (NSRect)mediaRect;
@end

@implementation ARRegions
- (instancetype)initWithFrame:(NSRect)frame {
    if ((self = [super initWithFrame:frame])) {
        _regions = [NSMutableArray array];
        _cursor = NSMakePoint(.5,.5);
        self.wantsLayer = YES;
        [self setAccessibilityElement:YES];
        [self setAccessibilityRole:NSAccessibilityGroupRole];
        self.accessibilityLabel = L(@"区域选择", @"Select a region");
        self.accessibilityHelp = L(@"用方向键移动，空格选择两个角，删除键撤销。", @"Use arrows to move, Space to set each corner and Delete to undo.");
    }
    return self;
}
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)resignFirstResponder {
    self.keyboardCursor = NO;
    [self setNeedsDisplay:YES];
    return [super resignFirstResponder];
}
- (void)resetCursorRects {
    [self addCursorRect:self.bounds cursor:NSCursor.crosshairCursor];
}
- (NSRect)mediaRect {
    if (self.playerLayer && !CGRectIsEmpty(self.playerLayer.videoRect))
        return NSRectFromCGRect(self.playerLayer.videoRect);
    if (self.mediaSize.width <= 0 || self.mediaSize.height <= 0)
        return NSZeroRect;
    CGFloat scale = MIN(NSWidth(self.bounds) / self.mediaSize.width,
                        NSHeight(self.bounds) / self.mediaSize.height);
    CGFloat width = scale * self.mediaSize.width, height = scale * self.mediaSize.height;
    return NSMakeRect(NSMidX(self.bounds) - width / 2, NSMidY(self.bounds) - height / 2, width, height);
}
- (NSPoint)normalizedPoint:(NSEvent *)event {
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSRect image = self.mediaRect;
    if (NSIsEmptyRect(image)) return NSZeroPoint;
    return NSMakePoint(MAX(0, MIN(1, (p.x - NSMinX(image)) / NSWidth(image))),
                       MAX(0, MIN(1, (NSMaxY(image) - p.y) / NSHeight(image))));
}
- (void)invalidateRegions {
    self.accessibilityValue = [NSString stringWithFormat:L(@"%ld 处", @"%ld regions"), (long)self.regions.count];
    [self setNeedsDisplay:YES];
    if (self.onChange) self.onChange();
}
- (void)placeCorner {
    if (!self.selecting) {
        self.anchor = self.cursor;
        self.selecting = YES;
    } else {
        NSRect image = self.mediaRect;
        if (fabs(self.anchor.x - self.cursor.x) * NSWidth(image) < 2 ||
            fabs(self.anchor.y - self.cursor.y) * NSHeight(image) < 2) {
            NSBeep();
            return;
        }
        [self.regions addObject:@[@(MIN(self.anchor.x,self.cursor.x)),@(MIN(self.anchor.y,self.cursor.y)),
                                  @(MAX(self.anchor.x,self.cursor.x)),@(MAX(self.anchor.y,self.cursor.y))]];
        self.selecting = NO;
    }
    [self invalidateRegions];
}
- (void)undoRegion:(id)sender {
    if (self.selecting) self.selecting = NO;
    else if (self.regions.count) [self.regions removeLastObject];
    [self invalidateRegions];
}
- (void)mouseDown:(NSEvent *)event {
    [self.window makeFirstResponder:self];
    self.keyboardCursor = NO;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    if (!NSPointInRect(p, self.mediaRect)) { NSBeep(); return; }
    self.cursor = [self normalizedPoint:event];
    self.finishOnUp = self.selecting;
    if (!self.selecting) [self placeCorner];
}
- (void)mouseDragged:(NSEvent *)event {
    if (!self.selecting) return;
    self.cursor = [self normalizedPoint:event];
    self.finishOnUp = YES;
    [self setNeedsDisplay:YES];
}
- (void)mouseUp:(NSEvent *)event {
    if (self.selecting && self.finishOnUp) {
        self.cursor = [self normalizedPoint:event];
        [self placeCorner];
    }
    self.finishOnUp = NO;
}
- (void)keyDown:(NSEvent *)event {
    NSPoint p = self.cursor;
    NSRect image = self.mediaRect;
    if (NSIsEmptyRect(image)) { NSBeep(); return; }
    CGFloat step = (event.modifierFlags & NSEventModifierFlagShift) ? 10 : 1;
    switch (event.keyCode) {
        case kVK_LeftArrow: p.x -= step/NSWidth(image); break;
        case kVK_RightArrow: p.x += step/NSWidth(image); break;
        case kVK_UpArrow: p.y -= step/NSHeight(image); break;
        case kVK_DownArrow: p.y += step/NSHeight(image); break;
        case kVK_Space: [self placeCorner]; break;
        case kVK_Delete: [self undoRegion:nil]; break;
        case kVK_Escape:
            if (self.selecting) [self undoRegion:nil];
            else [super keyDown:event];
            return;
        default: [super keyDown:event]; return;
    }
    self.cursor = NSMakePoint(MAX(0,MIN(1,p.x)),MAX(0,MIN(1,p.y)));
    self.keyboardCursor = YES;
    [self setNeedsDisplay:YES];
}
- (void)drawRect:(NSRect)dirty {
    NSRect image = self.mediaRect;
    if (NSIsEmptyRect(image)) return;
    [NSGraphicsContext saveGraphicsState];
    NSRectClip(image);
    for (NSArray *box in self.regions) {
        NSRect rect = NSMakeRect(NSMinX(image) + [box[0] doubleValue] * NSWidth(image),
                                 NSMaxY(image) - [box[3] doubleValue] * NSHeight(image),
                                 ([box[2] doubleValue]-[box[0] doubleValue]) * NSWidth(image),
                                 ([box[3] doubleValue]-[box[1] doubleValue]) * NSHeight(image));
        [[NSColor colorWithWhite:.095 alpha:self.diffMode ? .55 : 1] setFill];
        NSRectFill(rect);
        [[NSColor colorWithWhite:1 alpha:.8] setStroke];
        [NSBezierPath strokeRect:rect];
    }
    NSPoint p = NSMakePoint(NSMinX(image)+self.cursor.x * NSWidth(image),
                            NSMaxY(image)-self.cursor.y * NSHeight(image));
    if (self.selecting) {
        NSPoint a = NSMakePoint(NSMinX(image)+self.anchor.x * NSWidth(image),
                                NSMaxY(image)-self.anchor.y * NSHeight(image));
        NSRect rect=NSMakeRect(MIN(a.x,p.x),MIN(a.y,p.y),fabs(p.x-a.x),fabs(p.y-a.y));
        [[NSColor colorWithWhite:0 alpha:.65] setFill];
        NSRectFill(rect);
        [NSColor.systemBlueColor setStroke];
        [NSBezierPath strokeRect:rect];
        [NSColor.whiteColor setFill];
        NSRectFill(NSMakeRect(a.x-2,a.y-2,4,4));
    }
    if (self.keyboardCursor) {
        [NSColor.systemOrangeColor setFill];
        NSRectFill(NSMakeRect(p.x-9,p.y-1,18,2));
        NSRectFill(NSMakeRect(p.x-1,p.y-9,2,18));
    }
    [NSGraphicsContext restoreGraphicsState];
}
@end
