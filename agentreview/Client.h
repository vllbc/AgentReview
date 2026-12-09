// AppKit-only views for the desktop client. Coordinates start at the top left.
@interface ARStack : NSView
@end
@implementation ARStack
- (BOOL)isFlipped {
    return YES;
}
@end

@interface ARSidebar : ARStack
@end
@implementation ARSidebar
- (void)drawRect:(NSRect)dirty {
    [NSColor.windowBackgroundColor setFill];
    NSRectFill(self.bounds);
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
    if ((event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask) ==
        NSEventModifierFlagCommand) {
        NSString *key = event.charactersIgnoringModifiers.lowercaseString;
        if ([key isEqual:@"w"]) {
            [self performClose:nil];
            return YES;
        }
        NSString *action =
            @{@"a" : @"selectAll:", @"v" : @"paste:", @"c" : @"copy:", @"x" : @"cut:"}[key];
        if (action && [NSApp sendAction:NSSelectorFromString(action) to:self.firstResponder from:self])
            return YES;
    }
    return [super performKeyEquivalent:event];
}
@end

@interface ARRow : NSButton
@property BOOL selectedRow;
@property BOOL hover;
@end
@implementation ARRow
- (BOOL)isFlipped {
    return YES;
}
- (NSView *)hitTest:(NSPoint)p {
    return [super hitTest:p] ? self : nil;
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
                                                         xRadius:9
                                                         yRadius:9];
    if (self.selectedRow) {
        [[NSColor.controlAccentColor colorWithAlphaComponent:.12] setFill];
        [path fill];
        [[NSColor.controlAccentColor colorWithAlphaComponent:.35] setStroke];
        [path stroke];
    } else if (self.hover || self.highlighted) {
        [[NSColor.labelColor colorWithAlphaComponent:.06] setFill];
        [path fill];
    }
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
static NSButton *control(NSView *view, NSString *text, NSRect frame, id owner, SEL action) {
    NSButton *button = [NSButton buttonWithTitle:text target:owner action:action];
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
static void rule(NSView *parent, CGFloat x, CGFloat y, CGFloat w, CGFloat h) {
    NSBox *line = [[NSBox alloc] initWithFrame:NSMakeRect(x, y, w, h)];
    line.boxType = NSBoxSeparator;
    [parent addSubview:line];
}
