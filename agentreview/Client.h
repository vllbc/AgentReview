// AppKit-only views and helpers for the desktop client. Coordinates start at the top left.
#import <Cocoa/Cocoa.h>

static NSString *relativeTimeText(double ts) {
    if (ts <= 1000)
        return @"";
    double diff = [[NSDate date] timeIntervalSince1970] - ts;
    if (diff < 0)
        diff = 0;
    if (diff < 60)
        return @"刚刚";
    if (diff < 3600)
        return [NSString stringWithFormat:@"%d 分钟前", (int)(diff / 60)];
    if (diff < 86400)
        return [NSString stringWithFormat:@"%d 小时前", (int)(diff / 3600)];
    if (diff < 172800)
        return @"昨天";
    if (diff < 86400 * 7)
        return [NSString stringWithFormat:@"%d 天前", (int)(diff / 86400)];
    NSDateFormatter *fmt = [NSDateFormatter new];
    fmt.dateFormat = @"MM-dd";
    return [fmt stringFromDate:[NSDate dateWithTimeIntervalSince1970:ts]];
}

@interface ARStack : NSView
@end
@implementation ARStack
- (BOOL)isFlipped {
    return YES;
}
@end

@interface ARSidebar : NSVisualEffectView
@end
@implementation ARSidebar
- (BOOL)isFlipped {
    return YES;
}
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        self.material = NSVisualEffectMaterialSidebar;
        self.blendingMode = NSVisualEffectBlendingModeBehindWindow;
        self.state = NSVisualEffectStateFollowsWindowActiveState;
    }
    return self;
}
@end

@interface ARSheet : ARStack
@end
@implementation ARSheet
- (void)drawRect:(NSRect)dirty {
    [NSColor.controlBackgroundColor setFill];
    NSRectFill(self.bounds);
}
@end

@interface ARClientWindow : NSWindow
@end
@implementation ARClientWindow
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    NSEventModifierFlags mods = event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    NSString *key = event.charactersIgnoringModifiers.lowercaseString;
    if (mods == NSEventModifierFlagCommand) {
        if ([key isEqual:@"w"]) {
            [self performClose:nil];
            return YES;
        }
        NSString *action = @{
            @"a" : @"selectAll:",
            @"v" : @"paste:",
            @"c" : @"copy:",
            @"x" : @"cut:",
            @"z" : @"undo:"
        }[key];
        if (action && [NSApp sendAction:NSSelectorFromString(action) to:self.firstResponder from:self])
            return YES;
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqual:@"z"]) {
        if ([NSApp sendAction:@selector(redo:) to:self.firstResponder from:self])
            return YES;
    }
    return [super performKeyEquivalent:event];
}
@end

@interface ARRow : NSButton
@property BOOL selectedRow;
@property BOOL hover;
@property SEL doubleAction;
@end
@implementation ARRow
- (BOOL)isFlipped {
    return YES;
}
- (NSView *)hitTest:(NSPoint)p {
    NSView *hit = [super hitTest:p];
    if (hit && [hit isKindOfClass:NSButton.class] && hit != self)
        return hit;
    return hit ? self : nil;
}
- (void)mouseDown:(NSEvent *)event {
    if (event.clickCount == 2 && self.doubleAction && self.target) {
        [self sendAction:self.action to:self.target];
        [self sendAction:self.doubleAction to:self.target];
        return;
    }
    [super mouseDown:event];
}
- (void)updateTrackingAreas {
    [super updateTrackingAreas];
    for (NSTrackingArea *t in self.trackingAreas)
        [self removeTrackingArea:t];
    [self addTrackingArea:[[NSTrackingArea alloc]
                              initWithRect:NSZeroRect
                                   options:NSTrackingInVisibleRect | NSTrackingMouseEnteredAndExited |
                                           NSTrackingActiveAlways
                                     owner:self
                                  userInfo:nil]];
}
- (void)mouseEntered:(NSEvent *)e {
    self.hover = YES;
    self.needsDisplay = YES;
}
- (void)mouseExited:(NSEvent *)e {
    self.hover = NO;
    self.needsDisplay = YES;
}
- (void)drawRect:(NSRect)dirty {
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 1, 1)
                                                         xRadius:8
                                                         yRadius:8];
    if (self.selectedRow) {
        [[NSColor.controlAccentColor colorWithAlphaComponent:.13] setFill];
        [path fill];
        [[NSColor.controlAccentColor colorWithAlphaComponent:.38] setStroke];
        [path stroke];
    } else if (self.hover || self.highlighted) {
        [[NSColor.labelColor colorWithAlphaComponent:.06] setFill];
        [path fill];
    }
}
@end

// Interactive visual markup canvas for arrows, boxes, step pins, freehand pen, and security mosaic redaction.
typedef NS_ENUM(NSInteger, ARMarkupTool) {
    ARMarkupToolNone = 0,
    ARMarkupToolArrow = 1,
    ARMarkupToolRect = 2,
    ARMarkupToolPin = 3,
    ARMarkupToolPen = 4,
    ARMarkupToolRedact = 5,
};

@interface ARMarkupShape : NSObject
@property ARMarkupTool tool;
@property NSPoint startNorm; // normalized [0..1] in image space (bottom-left origin)
@property NSPoint endNorm;
@property(strong) NSColor *color;
@property NSInteger stepNumber;
@property(strong) NSMutableArray<NSValue *> *points;
@end
@implementation ARMarkupShape
@end

@interface ARMarkupCanvas : NSView
@property(strong) NSImage *image;
@property ARMarkupTool tool;
@property(strong) NSColor *strokeColor;
@property(strong) NSMutableArray<ARMarkupShape *> *shapes;
@property(strong) ARMarkupShape *activeShape;
@property(copy) void (^onChange)(NSUInteger count);
- (NSRect)imageDrawRect;
- (void)undoLast;
- (void)clearAll;
- (NSImage *)renderedImage;
@end

@implementation ARMarkupCanvas
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _shapes = [NSMutableArray array];
        _tool = ARMarkupToolArrow;
        _strokeColor = [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
    }
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return YES;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (void)resetCursorRects {
    NSCursor *c = self.tool == ARMarkupToolNone ? NSCursor.arrowCursor : NSCursor.crosshairCursor;
    [self addCursorRect:self.bounds cursor:c];
}
- (NSRect)imageDrawRect {
    if (!self.image || self.image.size.width <= 0 || self.image.size.height <= 0)
        return self.bounds;
    NSRect b = NSInsetRect(self.bounds, 6, 6);
    CGFloat sx = b.size.width / self.image.size.width;
    CGFloat sy = b.size.height / self.image.size.height;
    CGFloat s = MIN(sx, sy);
    CGFloat w = self.image.size.width * s;
    CGFloat h = self.image.size.height * s;
    return NSMakeRect(b.origin.x + (b.size.width - w) * 0.5,
                      b.origin.y + (b.size.height - h) * 0.5, w, h);
}
- (NSPoint)normFromViewPoint:(NSPoint)pt {
    NSRect ir = [self imageDrawRect];
    if (ir.size.width <= 0 || ir.size.height <= 0)
        return NSZeroPoint;
    CGFloat nx = MIN(1.0, MAX(0.0, (pt.x - ir.origin.x) / ir.size.width));
    CGFloat ny = MIN(1.0, MAX(0.0, (pt.y - ir.origin.y) / ir.size.height));
    return NSMakePoint(nx, ny);
}
- (NSInteger)nextPinNumber {
    NSInteger maxN = 0;
    for (ARMarkupShape *sh in self.shapes) {
        if (sh.tool == ARMarkupToolPin && sh.stepNumber > maxN)
            maxN = sh.stepNumber;
    }
    return maxN + 1;
}
- (void)mouseDown:(NSEvent *)event {
    if (self.tool == ARMarkupToolNone || !self.image)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    if (!NSPointInRect(p, NSInsetRect([self imageDrawRect], -10, -10)))
        return;
    NSPoint norm = [self normFromViewPoint:p];
    if (self.tool == ARMarkupToolPin) {
        ARMarkupShape *pin = [ARMarkupShape new];
        pin.tool = ARMarkupToolPin;
        pin.startNorm = norm;
        pin.endNorm = norm;
        pin.color = self.strokeColor ?: [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
        pin.stepNumber = [self nextPinNumber];
        [self.shapes addObject:pin];
        [self setNeedsDisplay:YES];
        if (self.onChange)
            self.onChange(self.shapes.count);
        return;
    }
    ARMarkupShape *s = [ARMarkupShape new];
    s.tool = self.tool;
    s.startNorm = norm;
    s.endNorm = norm;
    s.color = self.strokeColor ?: [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
    if (self.tool == ARMarkupToolPen) {
        s.points = [NSMutableArray arrayWithObject:[NSValue valueWithPoint:norm]];
    }
    self.activeShape = s;
    [self setNeedsDisplay:YES];
}
- (void)mouseDragged:(NSEvent *)event {
    if (!self.activeShape)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSPoint norm = [self normFromViewPoint:p];
    self.activeShape.endNorm = norm;
    if (self.activeShape.tool == ARMarkupToolPen) {
        NSPoint last = [self.activeShape.points.lastObject pointValue];
        if (hypot(norm.x - last.x, norm.y - last.y) > 0.004)
            [self.activeShape.points addObject:[NSValue valueWithPoint:norm]];
    }
    [self setNeedsDisplay:YES];
}
- (void)mouseUp:(NSEvent *)event {
    if (!self.activeShape)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSPoint norm = [self normFromViewPoint:p];
    self.activeShape.endNorm = norm;
    BOOL keep = NO;
    if (self.activeShape.tool == ARMarkupToolPen) {
        [self.activeShape.points addObject:[NSValue valueWithPoint:norm]];
        keep = self.activeShape.points.count >= 2;
    } else {
        CGFloat dx = fabs(self.activeShape.endNorm.x - self.activeShape.startNorm.x);
        CGFloat dy = fabs(self.activeShape.endNorm.y - self.activeShape.startNorm.y);
        keep = hypot(dx, dy) > 0.015;
    }
    if (keep) {
        [self.shapes addObject:self.activeShape];
        if (self.onChange)
            self.onChange(self.shapes.count);
    }
    self.activeShape = nil;
    [self setNeedsDisplay:YES];
}
- (void)undoLast {
    if (self.shapes.count) {
        [self.shapes removeLastObject];
        [self setNeedsDisplay:YES];
        if (self.onChange)
            self.onChange(self.shapes.count);
    }
}
- (void)clearAll {
    if (self.shapes.count) {
        [self.shapes removeAllObjects];
        [self setNeedsDisplay:YES];
        if (self.onChange)
            self.onChange(0);
    }
}
+ (void)drawShape:(ARMarkupShape *)s inRect:(NSRect)ir lineScale:(CGFloat)scale {
    NSPoint a = NSMakePoint(ir.origin.x + s.startNorm.x * ir.size.width,
                            ir.origin.y + s.startNorm.y * ir.size.height);
    NSPoint b = NSMakePoint(ir.origin.x + s.endNorm.x * ir.size.width,
                            ir.origin.y + s.endNorm.y * ir.size.height);
    NSColor *accent = s.color ?: [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];

    if (s.tool == ARMarkupToolRedact) {
        NSRect r = NSMakeRect(MIN(a.x, b.x), MIN(a.y, b.y), fabs(b.x - a.x), fabs(b.y - a.y));
        if (r.size.width < 1 || r.size.height < 1)
            return;
        [NSGraphicsContext saveGraphicsState];
        NSBezierPath *clip = [NSBezierPath bezierPathWithRoundedRect:r xRadius:3 * scale yRadius:3 * scale];
        [clip addClip];
        // Irreversible 2-tone security mosaic tiles (100% destroys underlying PII pixels).
        NSColor *dark = [NSColor colorWithRed:0.094 green:0.098 blue:0.114 alpha:1.0];
        NSColor *mid = [NSColor colorWithRed:0.165 green:0.173 blue:0.196 alpha:1.0];
        [dark setFill];
        NSRectFill(r);
        CGFloat tile = MAX(6.0, 7.0 * scale);
        [mid setFill];
        NSInteger cols = (NSInteger)ceil(r.size.width / tile);
        NSInteger rows = (NSInteger)ceil(r.size.height / tile);
        for (NSInteger row = 0; row < rows; row++) {
            for (NSInteger col = 0; col < cols; col++) {
                if ((row + col) % 2 == 0) {
                    NSRectFill(NSMakeRect(r.origin.x + col * tile, r.origin.y + row * tile, tile, tile));
                }
            }
        }
        [NSGraphicsContext restoreGraphicsState];
        [[NSColor colorWithWhite:1.0 alpha:0.22] setStroke];
        clip.lineWidth = MAX(1.0, 1.0 * scale);
        [clip stroke];
        return;
    }
    if (s.tool == ARMarkupToolPin) {
        CGFloat dia = MAX(20.0, 22.0 * scale);
        NSRect circle = NSMakeRect(a.x - dia * 0.5, a.y - dia * 0.5, dia, dia);
        NSBezierPath *oval = [NSBezierPath bezierPathWithOvalInRect:circle];
        [accent setFill];
        [oval fill];
        [NSColor.whiteColor setStroke];
        oval.lineWidth = MAX(1.6, 1.8 * scale);
        [oval stroke];
        NSString *num = [NSString stringWithFormat:@"%ld", (long)MAX(1, s.stepNumber)];
        NSFont *font = [NSFont systemFontOfSize:MAX(11.0, 12.0 * scale) weight:NSFontWeightBold];
        NSDictionary *attrs = @{
            NSFontAttributeName : font,
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize sz = [num sizeWithAttributes:attrs];
        [num drawAtPoint:NSMakePoint(a.x - sz.width * 0.5,
                                     a.y - sz.height * 0.5 - font.descender * 0.25)
          withAttributes:attrs];
        return;
    }
    if (s.tool == ARMarkupToolPen && s.points.count >= 2) {
        NSBezierPath *stroke = [NSBezierPath bezierPath];
        stroke.lineWidth = MAX(2.4, 3.0 * scale);
        stroke.lineCapStyle = NSLineCapStyleRound;
        stroke.lineJoinStyle = NSLineJoinStyleRound;
        for (NSUInteger i = 0; i < s.points.count; i++) {
            NSPoint np = [s.points[i] pointValue];
            NSPoint pt = NSMakePoint(ir.origin.x + np.x * ir.size.width,
                                     ir.origin.y + np.y * ir.size.height);
            if (i == 0)
                [stroke moveToPoint:pt];
            else
                [stroke lineToPoint:pt];
        }
        [accent setStroke];
        [stroke stroke];
        return;
    }
    if (s.tool == ARMarkupToolRect) {
        NSRect r = NSMakeRect(MIN(a.x, b.x), MIN(a.y, b.y), fabs(b.x - a.x), fabs(b.y - a.y));
        [[accent colorWithAlphaComponent:0.10] setFill];
        NSBezierPath *box = [NSBezierPath bezierPathWithRoundedRect:r xRadius:3 * scale yRadius:3 * scale];
        [box fill];
        box.lineWidth = MAX(2.0, 2.5 * scale);
        [accent setStroke];
        [box stroke];
        return;
    }
    if (s.tool == ARMarkupToolArrow) {
        CGFloat angle = atan2(b.y - a.y, b.x - a.x);
        CGFloat len = hypot(b.x - a.x, b.y - a.y);
        CGFloat headLen = MIN(len * 0.45, MAX(10.0, 13.0 * scale));
        CGFloat headAngle = M_PI / 6.2;
        NSPoint shaftEnd = NSMakePoint(b.x - headLen * 0.72 * cos(angle),
                                       b.y - headLen * 0.72 * sin(angle));
        NSBezierPath *shaft = [NSBezierPath bezierPath];
        shaft.lineWidth = MAX(2.2, 2.8 * scale);
        shaft.lineCapStyle = NSLineCapStyleRound;
        [shaft moveToPoint:a];
        [shaft lineToPoint:shaftEnd];
        [accent setStroke];
        [shaft stroke];

        NSBezierPath *head = [NSBezierPath bezierPath];
        [head moveToPoint:b];
        [head lineToPoint:NSMakePoint(b.x - headLen * cos(angle - headAngle),
                                      b.y - headLen * sin(angle - headAngle))];
        [head lineToPoint:NSMakePoint(b.x - headLen * cos(angle + headAngle),
                                      b.y - headLen * sin(angle + headAngle))];
        [head closePath];
        [accent setFill];
        [head fill];
    }
}
- (void)drawRect:(NSRect)dirtyRect {
    if (!self.image)
        return;
    NSRect ir = [self imageDrawRect];
    [self.image drawInRect:ir fromRect:NSZeroRect operation:NSCompositingOperationSourceOver fraction:1.0];
    for (ARMarkupShape *s in self.shapes)
        [ARMarkupCanvas drawShape:s inRect:ir lineScale:1.0];
    if (self.activeShape)
        [ARMarkupCanvas drawShape:self.activeShape inRect:ir lineScale:1.0];
}
- (NSImage *)renderedImage {
    if (!self.image || !self.shapes.count)
        return self.image;
    CGImageRef cg = [self.image CGImageForProposedRect:NULL context:nil hints:nil];
    NSInteger pxW = cg ? (NSInteger)CGImageGetWidth(cg) : (NSInteger)round(self.image.size.width);
    NSInteger pxH = cg ? (NSInteger)CGImageGetHeight(cg) : (NSInteger)round(self.image.size.height);
    if (pxW <= 0 || pxH <= 0)
        return self.image;
    NSBitmapImageRep *rep =
        [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
                                                pixelsWide:pxW
                                                pixelsHigh:pxH
                                             bitsPerSample:8
                                           samplesPerPixel:4
                                                  hasAlpha:YES
                                                  isPlanar:NO
                                            colorSpaceName:NSCalibratedRGBColorSpace
                                               bytesPerRow:0
                                              bitsPerPixel:0];
    if (!rep)
        return self.image;
    NSRect canvasRect = NSMakeRect(0, 0, pxW, pxH);
    CGFloat scale = MAX(1.0, MIN(3.0, (CGFloat)pxW / MAX(1.0, [self imageDrawRect].size.width)));
    NSGraphicsContext *ctx = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext.currentContext = ctx;
    [self.image drawInRect:canvasRect
                  fromRect:NSZeroRect
                 operation:NSCompositingOperationCopy
                  fraction:1.0];
    for (ARMarkupShape *s in self.shapes)
        [ARMarkupCanvas drawShape:s inRect:canvasRect lineScale:scale];
    [NSGraphicsContext restoreGraphicsState];
    NSImage *out = [[NSImage alloc] initWithSize:NSMakeSize(pxW, pxH)];
    [out addRepresentation:rep];
    return out;
}
@end

static NSImage *cropImageProportional(NSImage *srcImg, NSRect normRect) {
    if (!srcImg || normRect.size.width <= 0 || normRect.size.height <= 0)
        return nil;
    CGImageRef cg = [srcImg CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg)
        return nil;
    CGFloat pw = (CGFloat)CGImageGetWidth(cg);
    CGFloat ph = (CGFloat)CGImageGetHeight(cg);
    // normRect uses bottom-left origin; CGImage uses top-left origin.
    CGRect cropPx = CGRectIntegral(CGRectMake(
        normRect.origin.x * pw,
        (1.0 - NSMaxY(normRect)) * ph,
        normRect.size.width * pw,
        normRect.size.height * ph));
    cropPx = CGRectIntersection(cropPx, CGRectMake(0, 0, pw, ph));
    if (CGRectIsEmpty(cropPx) || cropPx.size.width < 2 || cropPx.size.height < 2)
        return nil;
    CGImageRef sub = CGImageCreateWithImageInRect(cg, cropPx);
    if (!sub)
        return nil;
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithCGImage:sub];
    CGImageRelease(sub);
    NSImage *out = [[NSImage alloc] initWithSize:NSMakeSize(rep.pixelsWide, rep.pixelsHigh)];
    [out addRepresentation:rep];
    return out;
}

// Appearance-aware rounded pill / keycap with true vertical text centering.
@interface ARPillView : NSView
@property(copy) NSString *text;
@property(strong) NSFont *font;
@property(strong) NSColor *fgColor;
@property(strong) NSColor *bgColor;
@property(strong) NSColor *borderColor;
@property CGFloat radius;
@end
@implementation ARPillView
- (void)drawRect:(NSRect)dirtyRect {
    NSRect b = self.borderColor ? NSInsetRect(self.bounds, 0.5, 0.5) : self.bounds;
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b xRadius:self.radius yRadius:self.radius];
    if (self.bgColor) {
        [self.bgColor setFill];
        [path fill];
    }
    if (self.borderColor) {
        path.lineWidth = 1.0;
        [self.borderColor setStroke];
        [path stroke];
    }
    if (!self.text.length)
        return;
    NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
    ps.alignment = NSTextAlignmentCenter;
    ps.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *attrs = @{
        NSFontAttributeName : self.font ?: [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold],
        NSForegroundColorAttributeName : self.fgColor ?: NSColor.labelColor,
        NSParagraphStyleAttributeName : ps,
    };
    NSSize sz = [self.text sizeWithAttributes:attrs];
    CGFloat y = floor((self.bounds.size.height - sz.height) * 0.5);
    [self.text drawInRect:NSMakeRect(6, y, MAX(4, self.bounds.size.width - 12), ceil(sz.height))
           withAttributes:attrs];
}
@end

// Click-through dashed red boundary overlay shown while recording a screen region.
@interface ARRecordBorderView : NSView
@end
@implementation ARRecordBorderView
- (void)drawRect:(NSRect)dirtyRect {
    NSRect r = NSInsetRect(self.bounds, 2.0, 2.0);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:r xRadius:4 yRadius:4];
    path.lineWidth = 2.5;
    CGFloat dash[2] = {7.0, 4.0};
    [path setLineDash:dash count:2 phase:0];
    [[NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:0.92] setStroke];
    [path stroke];
}
@end

static NSTextField *caption(NSView *view, NSString *text, NSRect frame, CGFloat size, BOOL bold) {
    NSTextField *field = [NSTextField labelWithString:text ?: @""];
    field.font = [NSFont systemFontOfSize:size weight:bold ? NSFontWeightSemibold : NSFontWeightRegular];
    field.textColor = bold ? NSColor.labelColor : NSColor.secondaryLabelColor;
    field.frame = frame;
    field.lineBreakMode = NSLineBreakByTruncatingTail;
    field.maximumNumberOfLines = 1;
    [view addSubview:field];
    return field;
}
static ARPillView *pillBadge(NSView *view, NSString *text, NSRect frame, NSColor *fg, NSColor *bg) {
    ARPillView *badge = [[ARPillView alloc] initWithFrame:frame];
    badge.text = text ?: @"";
    badge.font = [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold];
    badge.fgColor = fg;
    badge.bgColor = bg;
    badge.radius = frame.size.height * 0.5;
    [view addSubview:badge];
    return badge;
}
static ARPillView *keyCap(NSView *view, NSString *text, CGFloat x, CGFloat y) {
    NSFont *font = [NSFont monospacedSystemFontOfSize:11.5 weight:NSFontWeightSemibold];
    NSSize sz = [text sizeWithAttributes:@{NSFontAttributeName : font}];
    CGFloat w = MAX(26, ceil(sz.width) + 14);
    ARPillView *cap = [[ARPillView alloc] initWithFrame:NSMakeRect(x, y, w, 22)];
    cap.text = text;
    cap.font = font;
    cap.fgColor = NSColor.labelColor;
    cap.bgColor = [NSColor.labelColor colorWithAlphaComponent:0.06];
    cap.borderColor = [NSColor.labelColor colorWithAlphaComponent:0.18];
    cap.radius = 5.5;
    [view addSubview:cap];
    return cap;
}
static NSButton *control(NSView *view, NSString *text, NSRect frame, id owner, SEL action) {
    NSButton *button = [NSButton buttonWithTitle:text target:owner action:action];
    button.bezelStyle = NSBezelStyleRounded;
    button.frame = frame;
    [view addSubview:button];
    return button;
}
static ARRow *choiceRow(NSView *parent, NSRect frame, id owner, SEL action, NSInteger tag, BOOL selected,
                        NSString *title) {
    ARRow *row = [[ARRow alloc] initWithFrame:frame];
    row.bordered = NO;
    row.title = @"";
    row.tag = tag;
    row.selectedRow = selected;
    row.target = owner;
    row.action = action;
    row.accessibilityLabel = title;
    [parent addSubview:row];
    return row;
}
static NSScrollView *scroller(NSView *parent, NSRect frame) {
    NSScrollView *scroll = [[NSScrollView alloc] initWithFrame:frame];
    scroll.drawsBackground = NO;
    scroll.hasVerticalScroller = YES;
    scroll.autohidesScrollers = YES;
    scroll.documentView =
        [[ARStack alloc] initWithFrame:NSMakeRect(0, 0, frame.size.width, frame.size.height)];
    [parent addSubview:scroll];
    return scroll;
}
static NSBox *rule(NSView *parent, CGFloat x, CGFloat y, CGFloat w, CGFloat h) {
    NSBox *line = [[NSBox alloc] initWithFrame:NSMakeRect(x, y, w, h)];
    line.boxType = NSBoxSeparator;
    [parent addSubview:line];
    return line;
}

// --- Bilingual UI (auto-detects system locale; overridable in Settings) ---
static NSString *const ARLanguageKey = @"AR.language";
static BOOL arUseEnglish(void) {
    NSString *pref = [NSUserDefaults.standardUserDefaults stringForKey:ARLanguageKey];
    if ([pref isEqualToString:@"en"])
        return YES;
    if ([pref isEqualToString:@"zh"])
        return NO;
    NSString *sysLang = NSLocale.preferredLanguages.firstObject ?: @"en";
    return ![sysLang hasPrefix:@"zh"];
}
static inline NSString *L(NSString *zh, NSString *en) {
    return arUseEnglish() ? en : zh;
}

// --- Per-app floating dock blocklist ---
static NSString *const ARDockHiddenAppsKey = @"AR.dockHiddenApps";
static NSArray<NSString *> *arHiddenDockApps(void) {
    NSArray *arr = [NSUserDefaults.standardUserDefaults arrayForKey:ARDockHiddenAppsKey];
    return [arr isKindOfClass:NSArray.class] ? arr : @[];
}
static BOOL arIsAppDockHidden(NSString *bundleId) {
    return bundleId.length && [arHiddenDockApps() containsObject:bundleId];
}
static void arHideDockForBundleId(NSString *bundleId) {
    if (!bundleId.length)
        return;
    NSMutableArray *list = [arHiddenDockApps() mutableCopy];
    if (![list containsObject:bundleId]) {
        [list addObject:bundleId];
        [NSUserDefaults.standardUserDefaults setObject:list forKey:ARDockHiddenAppsKey];
    }
}
static void arClearHiddenDockApps(void) {
    [NSUserDefaults.standardUserDefaults removeObjectForKey:ARDockHiddenAppsKey];
}

// --- Customizable global hotkeys ---
static NSString *const ARHotkeyAnnotateKey = @"AR.hotkeyAnnotate";
static NSString *const ARHotkeyRecordKey = @"AR.hotkeyRecord";

static NSDictionary *arKeyCodeMap(void) {
    static NSDictionary *map;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      map = @{
          @(kVK_ANSI_A) : @"A", @(kVK_ANSI_B) : @"B", @(kVK_ANSI_C) : @"C", @(kVK_ANSI_D) : @"D",
          @(kVK_ANSI_E) : @"E", @(kVK_ANSI_F) : @"F", @(kVK_ANSI_G) : @"G", @(kVK_ANSI_H) : @"H",
          @(kVK_ANSI_I) : @"I", @(kVK_ANSI_J) : @"J", @(kVK_ANSI_K) : @"K", @(kVK_ANSI_L) : @"L",
          @(kVK_ANSI_M) : @"M", @(kVK_ANSI_N) : @"N", @(kVK_ANSI_O) : @"O", @(kVK_ANSI_P) : @"P",
          @(kVK_ANSI_Q) : @"Q", @(kVK_ANSI_R) : @"R", @(kVK_ANSI_S) : @"S", @(kVK_ANSI_T) : @"T",
          @(kVK_ANSI_U) : @"U", @(kVK_ANSI_V) : @"V", @(kVK_ANSI_W) : @"W", @(kVK_ANSI_X) : @"X",
          @(kVK_ANSI_Y) : @"Y", @(kVK_ANSI_Z) : @"Z", @(kVK_ANSI_0) : @"0", @(kVK_ANSI_1) : @"1",
          @(kVK_ANSI_2) : @"2", @(kVK_ANSI_3) : @"3", @(kVK_ANSI_4) : @"4", @(kVK_ANSI_5) : @"5",
          @(kVK_ANSI_6) : @"6", @(kVK_ANSI_7) : @"7", @(kVK_ANSI_8) : @"8", @(kVK_ANSI_9) : @"9",
          @(kVK_F1) : @"F1", @(kVK_F2) : @"F2", @(kVK_F3) : @"F3", @(kVK_F4) : @"F4",
          @(kVK_F5) : @"F5", @(kVK_F6) : @"F6", @(kVK_F7) : @"F7", @(kVK_F8) : @"F8",
      };
    });
    return map;
}
static NSString *arKeyDisplay(uint32_t keyCode) {
    return arKeyCodeMap()[@(keyCode)] ?: @"A";
}
static NSString *arKeyEquivalent(uint32_t keyCode) {
    NSString *d = arKeyDisplay(keyCode);
    return d.length == 1 ? d.lowercaseString : @"";
}
static NSEventModifierFlags arCarbonToCocoaMods(uint32_t mods) {
    NSEventModifierFlags f = 0;
    if (mods & cmdKey) f |= NSEventModifierFlagCommand;
    if (mods & optionKey) f |= NSEventModifierFlagOption;
    if (mods & shiftKey) f |= NSEventModifierFlagShift;
    if (mods & controlKey) f |= NSEventModifierFlagControl;
    return f;
}
static uint32_t arCocoaToCarbonMods(NSEventModifierFlags flags) {
    uint32_t m = 0;
    if (flags & NSEventModifierFlagCommand) m |= cmdKey;
    if (flags & NSEventModifierFlagOption) m |= optionKey;
    if (flags & NSEventModifierFlagShift) m |= shiftKey;
    if (flags & NSEventModifierFlagControl) m |= controlKey;
    return m;
}
static NSString *arHotkeySummary(uint32_t keyCode, uint32_t mods) {
    NSMutableString *s = [NSMutableString string];
    if (mods & controlKey) [s appendString:@"⌃"];
    if (mods & optionKey) [s appendString:@"⌥"];
    if (mods & shiftKey) [s appendString:@"⇧"];
    if (mods & cmdKey) [s appendString:@"⌘"];
    [s appendString:arKeyDisplay(keyCode)];
    return s;
}
static void arLoadHotkey(NSString *prefKey, uint32_t defCode, uint32_t defMods,
                         uint32_t *outCode, uint32_t *outMods) {
    NSDictionary *d = [NSUserDefaults.standardUserDefaults dictionaryForKey:prefKey];
    if ([d isKindOfClass:NSDictionary.class] && d[@"keyCode"] && d[@"mods"]) {
        uint32_t c = [d[@"keyCode"] unsignedIntValue];
        uint32_t m = [d[@"mods"] unsignedIntValue];
        if (arKeyCodeMap()[@(c)] && (m & (cmdKey | optionKey | controlKey))) {
            *outCode = c;
            *outMods = m;
            return;
        }
    }
    *outCode = defCode;
    *outMods = defMods;
}
static void arSaveHotkey(NSString *prefKey, uint32_t keyCode, uint32_t mods) {
    [NSUserDefaults.standardUserDefaults
        setObject:@{@"keyCode" : @(keyCode), @"mods" : @(mods)}
           forKey:prefKey];
}

@interface ARHotkeyRecorderButton : NSButton
@property BOOL recordingHotkey;
@property uint32_t currentKeyCode;
@property uint32_t currentMods;
@property(copy) void (^onRecord)(uint32_t keyCode, uint32_t mods);
- (void)refreshTitle;
@end
@implementation ARHotkeyRecorderButton
- (BOOL)acceptsFirstResponder {
    return YES;
}
- (void)refreshTitle {
    self.title = self.recordingHotkey
                     ? L(@"按下快捷键… (Esc取消)", @"Press keys… (Esc)")
                     : arHotkeySummary(self.currentKeyCode, self.currentMods);
}
- (void)mouseDown:(NSEvent *)event {
    self.recordingHotkey = !self.recordingHotkey;
    [self refreshTitle];
    if (self.recordingHotkey)
        [self.window makeFirstResponder:self];
}
- (BOOL)resignFirstResponder {
    if (self.recordingHotkey) {
        self.recordingHotkey = NO;
        [self refreshTitle];
    }
    return [super resignFirstResponder];
}
- (BOOL)handleKeyEvent:(NSEvent *)event {
    if (!self.recordingHotkey)
        return NO;
    if (event.keyCode == kVK_Escape) {
        self.recordingHotkey = NO;
        [self refreshTitle];
        return YES;
    }
    NSEventModifierFlags flags =
        event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    uint32_t mods = arCocoaToCarbonMods(flags);
    uint32_t kc = event.keyCode;
    if (!(mods & (cmdKey | optionKey | controlKey)) || !arKeyCodeMap()[@(kc)]) {
        NSBeep();
        return YES;
    }
    self.currentKeyCode = kc;
    self.currentMods = mods;
    self.recordingHotkey = NO;
    [self refreshTitle];
    if (self.onRecord)
        self.onRecord(kc, mods);
    return YES;
}
- (void)keyDown:(NSEvent *)event {
    if (![self handleKeyEvent:event])
        [super keyDown:event];
}
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    if (self.recordingHotkey)
        return [self handleKeyEvent:event];
    return [super performKeyEquivalent:event];
}
@end

// --- Local Vision OCR sensitive credential detector (bottom-left normalized rects) ---
static NSArray<NSValue *> *arDetectSecretRects(NSImage *img) {
    if (!img)
        return @[];
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg)
        return @[];
    static NSRegularExpression *re;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      NSString *pat =
          @"(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
          @"AIza[0-9A-Za-z_-]{26,}|xox[baprs]-[A-Za-z0-9-]{10,}|Bearer\\s+[A-Za-z0-9._-]{16,}|"
          @"-----BEGIN [A-Z ]*PRIVATE KEY-----)";
      re = [NSRegularExpression regularExpressionWithPattern:pat options:0 error:nil];
    });
    if (!re)
        return @[];
    VNRecognizeTextRequest *req = [[VNRecognizeTextRequest alloc] initWithCompletionHandler:nil];
    req.recognitionLevel = VNRequestTextRecognitionLevelFast;
    req.usesLanguageCorrection = NO;
    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:cg options:@{}];
    NSError *err = nil;
    if (![handler performRequests:@[ req ] error:&err] || err)
        return @[];
    NSMutableArray<NSValue *> *rects = [NSMutableArray array];
    for (VNRecognizedTextObservation *obs in req.results) {
        VNRecognizedText *top = [obs topCandidates:1].firstObject;
        NSString *s = top.string;
        if (!s.length)
            continue;
        NSArray<NSTextCheckingResult *> *matches =
            [re matchesInString:s options:0 range:NSMakeRange(0, s.length)];
        for (NSTextCheckingResult *m in matches) {
            NSError *boxErr = nil;
            VNRectangleObservation *box = [top boundingBoxForRange:m.range error:&boxErr];
            CGRect r = box ? box.boundingBox : obs.boundingBox;
            if (r.size.width > 0.005 && r.size.height > 0.005)
                [rects addObject:[NSValue valueWithRect:NSRectFromCGRect(r)]];
        }
    }
    return rects;
}
