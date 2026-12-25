// AppKit-only views and helpers for the desktop client. Coordinates start at the top left.
#import <Cocoa/Cocoa.h>
#import <ImageIO/ImageIO.h>

static NSCache<NSString *, NSImage *> *arThumbCache(void) {
    static NSCache *cache;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      cache = [NSCache new];
      cache.countLimit = 48;
    });
    return cache;
}

static void arLoadThumbAsync(NSString *path, CGFloat maxPx, void (^apply)(NSImage *img)) {
    if (!path.length || !apply)
        return;
    NSString *key = [NSString stringWithFormat:@"%@@%.0f", path, maxPx];
    NSImage *cached = [arThumbCache() objectForKey:key];
    if (cached) {
        apply(cached);
        return;
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSURL *url = [NSURL fileURLWithPath:path];
      CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
      if (!src)
          return;
      NSDictionary *opts = @{
          (id)kCGImageSourceCreateThumbnailFromImageAlways : @YES,
          (id)kCGImageSourceCreateThumbnailWithTransform : @YES,
          (id)kCGImageSourceThumbnailMaxPixelSize : @((NSInteger)MAX(64, maxPx)),
      };
      CGImageRef cg = CGImageSourceCreateThumbnailAtIndex(src, 0, (__bridge CFDictionaryRef)opts);
      CFRelease(src);
      if (!cg)
          return;
      NSImage *img = [[NSImage alloc] initWithCGImage:cg size:NSZeroSize];
      CGImageRelease(cg);
      if (!img)
          return;
      [arThumbCache() setObject:img forKey:key];
      dispatch_async(dispatch_get_main_queue(), ^{
        apply(img);
      });
    });
}

static BOOL arUseEnglish(void);
static inline NSString *L(NSString *zh, NSString *en);

static NSString *relativeTimeText(double ts) {
    if (ts <= 1000)
        return @"";
    double diff = [[NSDate date] timeIntervalSince1970] - ts;
    if (diff < 0)
        diff = 0;
    BOOL en = arUseEnglish();
    if (diff < 60)
        return en ? @"Just now" : @"刚刚";
    if (diff < 3600)
        return [NSString stringWithFormat:en ? @"%dm ago" : @"%d 分钟前", (int)(diff / 60)];
    if (diff < 86400)
        return [NSString stringWithFormat:en ? @"%dh ago" : @"%d 小时前", (int)(diff / 3600)];
    if (diff < 172800)
        return en ? @"Yesterday" : @"昨天";
    if (diff < 86400 * 7)
        return [NSString stringWithFormat:en ? @"%dd ago" : @"%d 天前", (int)(diff / 86400)];
    NSDateFormatter *fmt = [NSDateFormatter new];
    fmt.dateFormat = @"MM-dd";
    return [fmt stringFromDate:[NSDate dateWithTimeIntervalSince1970:ts]];
}

// --- Adaptive macOS Craft Design System Palette ---
static BOOL arIsDarkAppearance(NSAppearance *ap) {
    NSAppearance *eff = ap ?: NSApp.effectiveAppearance;
    NSAppearanceName best = [eff bestMatchFromAppearancesWithNames:@[
        NSAppearanceNameAqua, NSAppearanceNameDarkAqua
    ]];
    return [best isEqualToString:NSAppearanceNameDarkAqua];
}
static NSColor *arDynamicColor(NSColor *light, NSColor *dark) {
    return [NSColor colorWithName:nil
                  dynamicProvider:^NSColor *(NSAppearance *ap) {
                    return arIsDarkAppearance(ap) ? dark : light;
                  }];
}
static NSColor *arCanvasBg(void) {
    return arDynamicColor([NSColor colorWithRed:0.961 green:0.965 blue:0.976 alpha:1.0],
                          [NSColor colorWithRed:0.075 green:0.079 blue:0.094 alpha:1.0]);
}
static NSColor *arCardBg(void) {
    return arDynamicColor([NSColor colorWithWhite:1.0 alpha:1.0],
                          [NSColor colorWithRed:0.125 green:0.133 blue:0.156 alpha:1.0]);
}
static NSColor *arCardBorder(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.068],
                          [NSColor colorWithWhite:1.0 alpha:0.072]);
}
static NSColor *arCardBorderHover(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.13],
                          [NSColor colorWithWhite:1.0 alpha:0.15]);
}
static NSColor *arHairlineColor(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.055],
                          [NSColor colorWithWhite:1.0 alpha:0.068]);
}
static NSColor *arSubtleSurface(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.042],
                          [NSColor colorWithWhite:1.0 alpha:0.062]);
}
static NSColor *arHoverSurface(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.072],
                          [NSColor colorWithWhite:1.0 alpha:0.10]);
}
static NSColor *arSidebarActiveBg(void) {
    return arDynamicColor([NSColor colorWithWhite:1.0 alpha:0.88],
                          [NSColor colorWithWhite:1.0 alpha:0.095]);
}
static NSColor *arSidebarActiveBorder(void) {
    return arDynamicColor([NSColor colorWithRed:0.06 green:0.09 blue:0.18 alpha:0.07],
                          [NSColor clearColor]);
}
static NSColor *arStageBg(void) {
    return arDynamicColor([NSColor colorWithRed:0.935 green:0.941 blue:0.957 alpha:1.0],
                          [NSColor colorWithRed:0.058 green:0.062 blue:0.076 alpha:1.0]);
}
static NSColor *arAccentBlue(void) {
    return arDynamicColor([NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0],
                          [NSColor colorWithRed:0.376 green:0.647 blue:0.980 alpha:1.0]);
}
static NSColor *arBranchIndigo(void) {
    return arDynamicColor([NSColor colorWithRed:0.310 green:0.275 blue:0.898 alpha:1.0],
                          [NSColor colorWithRed:0.506 green:0.549 blue:0.973 alpha:1.0]);
}
static NSColor *arAccentBlueTop(void) {
    return [NSColor colorWithRed:0.176 green:0.427 blue:0.945 alpha:1.0];
}
static NSColor *arAccentBlueBottom(void) {
    return [NSColor colorWithRed:0.133 green:0.369 blue:0.898 alpha:1.0];
}
static NSColor *arAccentBlueHoverTop(void) {
    return [NSColor colorWithRed:0.145 green:0.388 blue:0.910 alpha:1.0];
}
static NSColor *arAccentBlueHover(void) {
    return [NSColor colorWithRed:0.110 green:0.329 blue:0.855 alpha:1.0];
}
static NSColor *arAgentTint(NSString *key) {
    if ([key isEqual:@"t3"])
        return [NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0];
    if ([key isEqual:@"codex"])
        return [NSColor colorWithRed:0.063 green:0.725 blue:0.506 alpha:1.0];
    if ([key isEqual:@"claude"])
        return [NSColor colorWithRed:0.918 green:0.345 blue:0.047 alpha:1.0];
    if ([key isEqual:@"agy"])
        return [NSColor colorWithRed:0.388 green:0.400 blue:0.945 alpha:1.0];
    if ([key isEqual:@"pi"])
        return [NSColor colorWithRed:0.882 green:0.114 blue:0.282 alpha:1.0];
    if ([key isEqual:@"gemini"])
        return [NSColor colorWithRed:0.008 green:0.518 blue:0.780 alpha:1.0];
    if ([key hasPrefix:@"online:"])
        return [NSColor colorWithRed:0.051 green:0.580 blue:0.533 alpha:1.0];
    return [NSColor colorWithRed:0.392 green:0.455 blue:0.545 alpha:1.0];
}

@interface ARStack : NSView
@end
@implementation ARStack
- (BOOL)isFlipped {
    return YES;
}
@end

// Live appearance-reactive surface view (never freezes CGColor on macOS Light <-> Dark switches).
@interface ARDynamicBox : NSView
@property(strong) NSColor *bgColor;
@property(strong) NSColor *borderColor;
@property CGFloat cornerRadius;
@property CGFloat borderWidth;
@property BOOL flippedCoords;
@property BOOL elevatedShadow;
@property BOOL blockWindowDrag;
@end
@implementation ARDynamicBox
- (BOOL)isFlipped {
    return self.flippedCoords;
}
- (BOOL)mouseDownCanMoveWindow {
    return !self.blockWindowDrag;
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect b = (self.borderColor && self.borderWidth > 0)
                   ? NSInsetRect(self.bounds, self.borderWidth * 0.5, self.borderWidth * 0.5)
                   : self.bounds;
    NSBezierPath *path = self.cornerRadius > 0
                             ? [NSBezierPath bezierPathWithRoundedRect:b
                                                               xRadius:self.cornerRadius
                                                               yRadius:self.cornerRadius]
                             : [NSBezierPath bezierPathWithRect:b];
    if (self.bgColor) {
        if (self.elevatedShadow) {
            [NSGraphicsContext saveGraphicsState];
            NSShadow *sh = [NSShadow new];
            sh.shadowBlurRadius = dark ? 4.0 : 5.0;
            sh.shadowOffset = NSMakeSize(0, -1.0);
            sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.25 : 0.05];
            [sh set];
            [self.bgColor setFill];
            [path fill];
            [NSGraphicsContext restoreGraphicsState];
        } else {
            [self.bgColor setFill];
            [path fill];
        }
    }
    if (self.borderColor && self.borderWidth > 0) {
        [self.borderColor setStroke];
        path.lineWidth = self.borderWidth;
        [path stroke];
    }
}
@end

@interface ARCardView : ARStack
@property CGFloat cornerRadius;
@end
@implementation ARCardView
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _cornerRadius = 12.0;
    }
    return self;
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect b = NSInsetRect(self.bounds, 1.0, 1.5);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b
                                                         xRadius:self.cornerRadius
                                                         yRadius:self.cornerRadius];
    [NSGraphicsContext saveGraphicsState];
    NSShadow *sh = [NSShadow new];
    sh.shadowBlurRadius = dark ? 4.0 : 5.0;
    sh.shadowOffset = NSMakeSize(0, dark ? -1.0 : -1.2);
    sh.shadowColor = dark ? [NSColor colorWithWhite:0 alpha:0.28]
                          : [NSColor colorWithRed:0.05 green:0.08 blue:0.18 alpha:0.055];
    [sh set];
    [arCardBg() setFill];
    [path fill];
    [NSGraphicsContext restoreGraphicsState];

    [arCardBorder() setStroke];
    path.lineWidth = 1.0;
    [path stroke];

    // Subtle top specular inner rim (tactile macOS Craft depth)
    [NSGraphicsContext saveGraphicsState];
    [path addClip];
    NSBezierPath *rim = [NSBezierPath bezierPath];
    [rim moveToPoint:NSMakePoint(b.origin.x + self.cornerRadius * 0.6, b.origin.y + 0.75)];
    [rim lineToPoint:NSMakePoint(NSMaxX(b) - self.cornerRadius * 0.6, b.origin.y + 0.75)];
    rim.lineWidth = 1.0;
    [[NSColor colorWithWhite:1.0 alpha:dark ? 0.08 : 0.85] setStroke];
    [rim stroke];
    [NSGraphicsContext restoreGraphicsState];
}
@end

static NSCache<NSString *, NSImage *> *arAgentIconCache(void) {
    static NSCache *cache;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      cache = [NSCache new];
      cache.countLimit = 32;
    });
    return cache;
}

static NSImage *arAgentBrandImage(NSString *agentKey, NSString *appPath, CGFloat size) {
    NSString *key = agentKey ?: @"";
    NSString *cacheKey = [NSString stringWithFormat:@"%@::%@::%.0f", key, appPath ?: @"", size];
    NSImage *cached = [arAgentIconCache() objectForKey:cacheKey];
    if (cached)
        return cached;

    // 1. Prefer the bundled authentic official brand logo PNG (128px Retina, zero runtime network).
    if (key.length) {
        NSString *safeKey = [[key componentsSeparatedByCharactersInSet:
                                      [[NSCharacterSet alphanumericCharacterSet] invertedSet]]
            componentsJoinedByString:@""];
        if (safeKey.length) {
            NSString *fileName = [safeKey stringByAppendingString:@".png"];
            NSMutableArray<NSString *> *brandDirs = [NSMutableArray array];
            if (NSBundle.mainBundle.resourcePath.length) {
                [brandDirs addObject:[NSBundle.mainBundle.resourcePath
                                         stringByAppendingPathComponent:@"brands"]];
            }
#if !defined(AR_PACKAGED)
            // Native tests run without an application bundle.
            NSString *srcDir = [[[NSString stringWithUTF8String:__FILE__]
                stringByDeletingLastPathComponent] stringByAppendingPathComponent:@"brands"];
            if (srcDir.length)
                [brandDirs addObject:srcDir];
#endif
            for (NSString *dir in brandDirs) {
                NSString *cand = [dir stringByAppendingPathComponent:fileName];
                if ([NSFileManager.defaultManager isReadableFileAtPath:cand]) {
                    NSImage *official = [[NSImage alloc] initWithContentsOfFile:cand];
                    if (official) {
                        official.size = NSMakeSize(size, size);
                        [arAgentIconCache() setObject:official forKey:cacheKey];
                        return official;
                    }
                }
            }
        }
    }

    // 2. Fall back to installed macOS .app icon if no bundled logo exists for this key.
    NSMutableArray<NSString *> *appCandidates = [NSMutableArray array];
    if (appPath.length)
        [appCandidates addObject:appPath];
    NSDictionary<NSString *, NSArray<NSString *> *> *knownApps = @{
        @"t3" : @[ @"T3 Code.app", @"T3 Code (Beta).app" ],
        @"claude" : @[ @"Claude.app" ],
        @"codex" : @[ @"Codex.app" ],
        @"opencode" : @[ @"OpenCode.app" ],
        @"agy" : @[ @"Antigravity.app" ],
        @"cursor" : @[ @"Cursor.app" ],
        @"windsurf" : @[ @"Windsurf.app" ],
        @"zed" : @[ @"Zed.app" ],
        @"vscode" : @[ @"Visual Studio Code.app" ],
    };
    NSArray<NSString *> *appRoots = @[
        @"/Applications",
        [NSHomeDirectory() stringByAppendingPathComponent:@"Applications"],
    ];
    for (NSString *appName in knownApps[key] ?: @[]) {
        for (NSString *root in appRoots) {
            [appCandidates addObject:[root stringByAppendingPathComponent:appName]];
        }
    }
    for (NSString *cand in appCandidates) {
        if ([NSFileManager.defaultManager fileExistsAtPath:cand]) {
            NSImage *realIcon = [NSWorkspace.sharedWorkspace iconForFile:cand];
            if (realIcon) {
                NSImage *sized = [realIcon copy];
                sized.size = NSMakeSize(size, size);
                [arAgentIconCache() setObject:sized forKey:cacheKey];
                return sized;
            }
        }
    }

    // 2. Crisp vector brand marks for CLI-only coding agents (Claude Code, Codex, Gemini, Pi, OpenCode, T3)
    if (![@[ @"claude", @"codex", @"gemini", @"pi", @"opencode", @"t3", @"agy" ] containsObject:key])
        return nil;

    NSImage *brand = [NSImage imageWithSize:NSMakeSize(size, size)
                                    flipped:NO
                             drawingHandler:^BOOL(NSRect r) {
                               NSRect b = NSInsetRect(r, 0.5, 0.5);
                               CGFloat rad = b.size.width * 0.24;
                               NSBezierPath *sq = [NSBezierPath bezierPathWithRoundedRect:b
                                                                                  xRadius:rad
                                                                                  yRadius:rad];
                               CGFloat cx = NSMidX(b), cy = NSMidY(b), s = b.size.width;
                               if ([key isEqual:@"claude"]) {
                                   // Anthropic Claude warm terracotta squircle + 12-ray starburst
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.878 green:0.514 blue:0.369 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.796 green:0.408 blue:0.267 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   [NSColor.whiteColor setStroke];
                                   for (int i = 0; i < 12; i++) {
                                       CGFloat ang = (CGFloat)i * (M_PI / 6.0);
                                       CGFloat inner = s * (i % 2 == 0 ? 0.08 : 0.11);
                                       CGFloat outer = s * (i % 2 == 0 ? 0.34 : 0.26);
                                       NSBezierPath *ray = [NSBezierPath bezierPath];
                                       ray.lineWidth = MAX(1.2, s * (i % 2 == 0 ? 0.075 : 0.055));
                                       ray.lineCapStyle = NSLineCapStyleRound;
                                       [ray moveToPoint:NSMakePoint(cx + cos(ang) * inner, cy + sin(ang) * inner)];
                                       [ray lineToPoint:NSMakePoint(cx + cos(ang) * outer, cy + sin(ang) * outer)];
                                       [ray stroke];
                                   }
                               } else if ([key isEqual:@"codex"]) {
                                   // OpenAI Codex obsidian squircle + hexagonal geometric blossom
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.125 green:0.149 blue:0.192 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.059 green:0.075 blue:0.102 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   [NSColor.whiteColor setStroke];
                                   CGFloat radHex = s * 0.27;
                                   for (int i = 0; i < 6; i++) {
                                       CGFloat a0 = (CGFloat)i * (M_PI / 3.0) + M_PI / 6.0;
                                       CGFloat a1 = a0 + M_PI / 1.5;
                                       NSBezierPath *pet = [NSBezierPath bezierPath];
                                       pet.lineWidth = MAX(1.2, s * 0.068);
                                       pet.lineCapStyle = NSLineCapStyleRound;
                                       [pet moveToPoint:NSMakePoint(cx + cos(a0) * radHex * 0.42, cy + sin(a0) * radHex * 0.42)];
                                       [pet lineToPoint:NSMakePoint(cx + cos(a0) * radHex, cy + sin(a0) * radHex)];
                                       [pet lineToPoint:NSMakePoint(cx + cos(a1) * radHex * 0.72, cy + sin(a1) * radHex * 0.72)];
                                       [pet stroke];
                                   }
                               } else if ([key isEqual:@"gemini"]) {
                                   // Google Gemini luminous sapphire-to-violet 4-point star
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.255 green:0.522 blue:0.957 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.569 green:0.353 blue:0.945 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-45.0];
                                   NSBezierPath *star = [NSBezierPath bezierPath];
                                   CGFloat rOut = s * 0.34, rIn = s * 0.09;
                                   [star moveToPoint:NSMakePoint(cx, cy + rOut)];
                                   [star curveToPoint:NSMakePoint(cx + rOut, cy)
                                        controlPoint1:NSMakePoint(cx + rIn, cy + rIn)
                                        controlPoint2:NSMakePoint(cx + rIn, cy + rIn)];
                                   [star curveToPoint:NSMakePoint(cx, cy - rOut)
                                        controlPoint1:NSMakePoint(cx + rIn, cy - rIn)
                                        controlPoint2:NSMakePoint(cx + rIn, cy - rIn)];
                                   [star curveToPoint:NSMakePoint(cx - rOut, cy)
                                        controlPoint1:NSMakePoint(cx - rIn, cy - rIn)
                                        controlPoint2:NSMakePoint(cx - rIn, cy - rIn)];
                                   [star curveToPoint:NSMakePoint(cx, cy + rOut)
                                        controlPoint1:NSMakePoint(cx - rIn, cy + rIn)
                                        controlPoint2:NSMakePoint(cx - rIn, cy + rIn)];
                                   [star closePath];
                                   [NSColor.whiteColor setFill];
                                   [star fill];
                               } else if ([key isEqual:@"pi"]) {
                                   // Pi indigo squircle + crisp bold π monogram
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.431 green:0.388 blue:0.965 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.310 green:0.275 blue:0.898 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   NSFont *f = [NSFont systemFontOfSize:s * 0.62 weight:NSFontWeightBold];
                                   NSDictionary *at = @{NSFontAttributeName : f, NSForegroundColorAttributeName : NSColor.whiteColor};
                                   NSSize tsz = [@"π" sizeWithAttributes:at];
                                   [@"π" drawAtPoint:NSMakePoint(cx - tsz.width * 0.5, cy - tsz.height * 0.5 + s * 0.03) withAttributes:at];
                               } else if ([key isEqual:@"t3"]) {
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.114 green:0.306 blue:0.847 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   NSFont *f = [NSFont monospacedSystemFontOfSize:s * 0.44 weight:NSFontWeightBold];
                                   NSDictionary *at = @{NSFontAttributeName : f, NSForegroundColorAttributeName : NSColor.whiteColor};
                                   NSSize tsz = [@"T3" sizeWithAttributes:at];
                                   [@"T3" drawAtPoint:NSMakePoint(cx - tsz.width * 0.5, cy - tsz.height * 0.5) withAttributes:at];
                               } else if ([key isEqual:@"agy"]) {
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.055 green:0.647 blue:0.914 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   NSBezierPath *tri = [NSBezierPath bezierPath];
                                   tri.lineWidth = MAX(1.6, s * 0.09);
                                   tri.lineCapStyle = NSLineCapStyleRound;
                                   tri.lineJoinStyle = NSLineJoinStyleRound;
                                   [tri moveToPoint:NSMakePoint(cx - s * 0.24, cy - s * 0.22)];
                                   [tri lineToPoint:NSMakePoint(cx, cy + s * 0.26)];
                                   [tri lineToPoint:NSMakePoint(cx + s * 0.24, cy - s * 0.22)];
                                   [NSColor.whiteColor setStroke];
                                   [tri stroke];
                               } else {
                                   NSGradient *g = [[NSGradient alloc]
                                       initWithStartingColor:[NSColor colorWithRed:0.14 green:0.16 blue:0.20 alpha:1.0]
                                                 endingColor:[NSColor colorWithRed:0.08 green:0.10 blue:0.13 alpha:1.0]];
                                   [g drawInBezierPath:sq angle:-90.0];
                                   NSFont *f = [NSFont monospacedSystemFontOfSize:s * 0.40 weight:NSFontWeightBold];
                                   NSDictionary *at = @{NSFontAttributeName : f, NSForegroundColorAttributeName : [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]};
                                   NSSize tsz = [@">_" sizeWithAttributes:at];
                                   [@">_" drawAtPoint:NSMakePoint(cx - tsz.width * 0.5, cy - tsz.height * 0.5) withAttributes:at];
                               }
                               BOOL isDarkMark = [key isEqual:@"codex"] || [key isEqual:@"opencode"];
                               [[NSColor colorWithWhite:1.0 alpha:isDarkMark ? 0.28 : 0.20] setStroke];
                               sq.lineWidth = isDarkMark ? 0.9 : 0.75;
                               [sq stroke];
                               return YES;
                             }];
    [arAgentIconCache() setObject:brand forKey:cacheKey];
    return brand;
}

@interface ARBadgeIcon : NSView
@property(copy) NSString *symbolName;
@property(strong) NSImage *customImage;
@property(strong) NSColor *tintColor;
@property CGFloat cornerRadius;
@property BOOL brandStyle;
@end
@implementation ARBadgeIcon
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _cornerRadius = 7.0;
    }
    return self;
}
- (void)drawRect:(NSRect)dirty {
    if (self.customImage) {
        BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
        NSRect b = self.bounds;
        CGFloat rad = MIN(b.size.width, b.size.height) * 0.24;
        [NSGraphicsContext saveGraphicsState];
        [[NSBezierPath bezierPathWithRoundedRect:b xRadius:rad yRadius:rad] addClip];
        [self.customImage drawInRect:b
                            fromRect:NSZeroRect
                           operation:NSCompositingOperationSourceOver
                            fraction:1.0
                      respectFlipped:YES
                               hints:@{NSImageHintInterpolation : @(NSImageInterpolationHigh)}];
        [NSGraphicsContext restoreGraphicsState];
        if (dark) {
            NSBezierPath *rim = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(b, 0.5, 0.5)
                                                                xRadius:rad
                                                                yRadius:rad];
            [[NSColor colorWithWhite:1.0 alpha:0.13] setStroke];
            rim.lineWidth = 0.85;
            [rim stroke];
        }
        return;
    }
    NSColor *tint = self.tintColor ?: arAccentBlue();
    NSRect b = NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *bg = [NSBezierPath bezierPathWithRoundedRect:b
                                                       xRadius:self.cornerRadius
                                                       yRadius:self.cornerRadius];
    NSColor *glyphColor = tint;
    if (self.brandStyle) {
        // Rich sapphire-to-indigo squircle emblem matching the macOS App Icon
        NSGradient *grad = [[NSGradient alloc]
            initWithStartingColor:[NSColor colorWithRed:0.231 green:0.510 blue:0.980 alpha:1.0]
                      endingColor:[NSColor colorWithRed:0.294 green:0.267 blue:0.882 alpha:1.0]];
        [grad drawInBezierPath:bg angle:self.isFlipped ? 90.0 : -90.0];
        [[NSColor colorWithWhite:1.0 alpha:0.26] setStroke];
        bg.lineWidth = 0.85;
        [bg stroke];
        glyphColor = NSColor.whiteColor;
    } else {
        NSGradient *wash = [[NSGradient alloc]
            initWithStartingColor:[tint colorWithAlphaComponent:0.17]
                      endingColor:[tint colorWithAlphaComponent:0.09]];
        [wash drawInBezierPath:bg angle:self.isFlipped ? 90.0 : -90.0];
        [[tint colorWithAlphaComponent:0.22] setStroke];
        bg.lineWidth = 0.75;
        [bg stroke];
    }
    if (!self.symbolName.length)
        return;
    NSImageSymbolConfiguration *cfg =
        [NSImageSymbolConfiguration configurationWithPointSize:MAX(11, self.bounds.size.height * 0.50)
                                                        weight:self.brandStyle ? NSFontWeightSemibold
                                                                               : NSFontWeightMedium];
    NSImage *img = [[NSImage imageWithSystemSymbolName:self.symbolName accessibilityDescription:nil]
        imageWithSymbolConfiguration:cfg];
    if (!img)
        return;
    NSImage *tinted = [img copy];
    [tinted lockFocus];
    [glyphColor set];
    NSRectFillUsingOperation(NSMakeRect(0, 0, tinted.size.width, tinted.size.height),
                             NSCompositingOperationSourceAtop);
    [tinted unlockFocus];
    NSPoint pt = NSMakePoint(floor((self.bounds.size.width - tinted.size.width) * 0.5),
                             floor((self.bounds.size.height - tinted.size.height) * 0.5));
    [tinted drawInRect:NSMakeRect(pt.x, pt.y, tinted.size.width, tinted.size.height)
              fromRect:NSZeroRect
             operation:NSCompositingOperationSourceOver
              fraction:1.0
        respectFlipped:YES
                 hints:nil];
}
@end

typedef NS_ENUM(NSInteger, ARBtnStyle) {
    ARBtnSecondary = 0,
    ARBtnPrimary = 1,
    ARBtnSubtle = 2,
    ARBtnDanger = 3,
    ARBtnGhost = 4,
    ARBtnTint = 5,
};

@interface ARActionButton : NSButton
@property ARBtnStyle btnStyle;
@property(copy) NSString *symbolName;
@property CGFloat cornerRadius;
@property CGFloat symbolPointSize;
@property BOOL symbolTrailing;
@property BOOL hovered;
@property BOOL activeState;
@end
@implementation ARActionButton
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        self.bordered = NO;
        _cornerRadius = 7.5;
    }
    return self;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return YES;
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
    self.hovered = YES;
    [self setNeedsDisplay:YES];
}
- (void)mouseExited:(NSEvent *)e {
    self.hovered = NO;
    [self setNeedsDisplay:YES];
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    CGFloat alpha = self.enabled ? 1.0 : 0.42;
    NSRect b = NSInsetRect(self.bounds, 0.75, 1.0);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b
                                                         xRadius:self.cornerRadius
                                                         yRadius:self.cornerRadius];
    NSColor *fill = nil;
    NSGradient *grad = nil;
    NSColor *stroke = nil;
    NSColor *fg = NSColor.labelColor;
    BOOL drawTopSheen = NO;
    BOOL drawElevation = NO;

    if (self.btnStyle == ARBtnPrimary) {
        if (!self.enabled) {
            fill = arSubtleSurface();
            stroke = arCardBorder();
            fg = NSColor.tertiaryLabelColor;
            alpha = 1.0;
        } else {
            grad = [[NSGradient alloc]
                initWithStartingColor:(self.hovered || self.highlighted) ? arAccentBlueHoverTop()
                                                                         : arAccentBlueTop()
                          endingColor:(self.hovered || self.highlighted) ? arAccentBlueHover()
                                                                         : arAccentBlueBottom()];
            stroke = [NSColor colorWithRed:0.06 green:0.20 blue:0.65 alpha:0.35];
            fg = NSColor.whiteColor;
            drawTopSheen = YES;
            drawElevation = YES;
        }
    } else if (self.btnStyle == ARBtnTint) {
        fill = (self.hovered || self.highlighted)
                   ? [arAccentBlue() colorWithAlphaComponent:0.17]
                   : [arAccentBlue() colorWithAlphaComponent:0.10];
        stroke = [arAccentBlue() colorWithAlphaComponent:0.24];
        fg = arAccentBlue();
    } else if (self.btnStyle == ARBtnDanger) {
        fill = (self.hovered || self.highlighted)
                   ? [NSColor.systemRedColor colorWithAlphaComponent:dark ? 0.22 : 0.16]
                   : [NSColor.systemRedColor colorWithAlphaComponent:dark ? 0.13 : 0.08];
        stroke = [NSColor.systemRedColor colorWithAlphaComponent:dark ? 0.26 : 0.22];
        fg = dark ? [NSColor colorWithRed:1.0 green:0.42 blue:0.38 alpha:1.0] : NSColor.systemRedColor;
    } else if (self.btnStyle == ARBtnGhost) {
        if (self.activeState) {
            fill = [arAccentBlue() colorWithAlphaComponent:0.12];
            stroke = [arAccentBlue() colorWithAlphaComponent:0.32];
            fg = arAccentBlue();
        } else {
            fill = (self.hovered || self.highlighted) ? arHoverSurface() : nil;
            stroke = nil;
            fg = NSColor.secondaryLabelColor;
            if (self.hovered || self.highlighted)
                fg = NSColor.labelColor;
        }
    } else if (self.btnStyle == ARBtnSubtle) {
        if (self.activeState) {
            fill = arCardBg();
            stroke = arCardBorder();
            fg = arAccentBlue();
        } else {
            fill = (self.hovered || self.highlighted) ? arHoverSurface() : arSubtleSurface();
            stroke = [arCardBorder() colorWithAlphaComponent:dark ? 0.08 : 0.065];
            fg = NSColor.labelColor;
        }
    } else {
        if (self.hovered || self.highlighted) {
            fill = arHoverSurface();
        } else {
            grad = [[NSGradient alloc]
                initWithStartingColor:dark ? [NSColor colorWithRed:0.165 green:0.173 blue:0.200 alpha:1.0]
                                           : [NSColor colorWithWhite:1.0 alpha:1.0]
                          endingColor:dark ? [NSColor colorWithRed:0.137 green:0.145 blue:0.169 alpha:1.0]
                                           : [NSColor colorWithRed:0.968 green:0.973 blue:0.984 alpha:1.0]];
        }
        stroke = (self.hovered || self.highlighted) ? arCardBorderHover() : arCardBorder();
        fg = NSColor.labelColor;
        drawElevation = !self.highlighted;
    }

    [NSGraphicsContext saveGraphicsState];
    CGContextSetAlpha(NSGraphicsContext.currentContext.CGContext, alpha);
    if (drawElevation && self.enabled) {
        [NSGraphicsContext saveGraphicsState];
        NSShadow *sh = [NSShadow new];
        if (self.btnStyle == ARBtnPrimary) {
            sh.shadowBlurRadius = 5.0;
            sh.shadowOffset = NSMakeSize(0, -1.5);
            sh.shadowColor = [arAccentBlue() colorWithAlphaComponent:dark ? 0.36 : 0.26];
        } else {
            sh.shadowBlurRadius = 2.0;
            sh.shadowOffset = NSMakeSize(0, -0.75);
            sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.24 : 0.055];
        }
        [sh set];
        if (grad)
            [grad drawInBezierPath:path angle:self.isFlipped ? 90.0 : -90.0];
        else if (fill) {
            [fill setFill];
            [path fill];
        }
        [NSGraphicsContext restoreGraphicsState];
    } else {
        if (grad)
            [grad drawInBezierPath:path angle:self.isFlipped ? 90.0 : -90.0];
        else if (fill) {
            [fill setFill];
            [path fill];
        }
    }
    if (drawTopSheen) {
        [NSGraphicsContext saveGraphicsState];
        [path addClip];
        NSBezierPath *sheen = [NSBezierPath bezierPath];
        CGFloat sy = self.isFlipped ? (b.origin.y + 0.75) : (NSMaxY(b) - 0.75);
        [sheen moveToPoint:NSMakePoint(b.origin.x + self.cornerRadius * 0.5, sy)];
        [sheen lineToPoint:NSMakePoint(NSMaxX(b) - self.cornerRadius * 0.5, sy)];
        sheen.lineWidth = 1.0;
        [[NSColor colorWithWhite:1.0 alpha:0.15] setStroke];
        [sheen stroke];
        [NSGraphicsContext restoreGraphicsState];
    }
    if (stroke) {
        [stroke setStroke];
        path.lineWidth = 1.0;
        [path stroke];
    }

    NSString *label = self.title ?: @"";
    NSFont *font = self.font ?: [NSFont systemFontOfSize:12.5 weight:NSFontWeightMedium];
    NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
    ps.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *attrs = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : fg,
        NSParagraphStyleAttributeName : ps,
    };
    NSSize txtSz = label.length ? [label sizeWithAttributes:attrs] : NSZeroSize;

    NSImage *iconImg = nil;
    CGFloat iconAlpha = alpha;
    if (self.symbolName.length) {
        CGFloat ptSz = self.symbolPointSize > 0 ? self.symbolPointSize : 12.0;
        NSImageSymbolConfiguration *cfg =
            [NSImageSymbolConfiguration configurationWithPointSize:ptSz
                                                            weight:NSFontWeightMedium];
        NSImage *raw = [[NSImage imageWithSystemSymbolName:self.symbolName
                                  accessibilityDescription:nil] imageWithSymbolConfiguration:cfg];
        if (raw) {
            NSColor *resolved = [fg colorUsingColorSpace:NSColorSpace.sRGBColorSpace] ?: fg;
            iconAlpha = alpha * resolved.alphaComponent;
            NSColor *opaqueFg = [resolved colorWithAlphaComponent:1.0];
            iconImg = [raw copy];
            [iconImg lockFocus];
            [opaqueFg set];
            NSRectFillUsingOperation(NSMakeRect(0, 0, iconImg.size.width, iconImg.size.height),
                                     NSCompositingOperationSourceAtop);
            [iconImg unlockFocus];
        }
    }
    CGFloat iconW = iconImg ? iconImg.size.width : 0.0;
    BOOL compact = self.btnStyle == ARBtnGhost && self.bounds.size.width < 72;
    CGFloat gap = (iconImg && label.length) ? (compact ? 2.0 : 5.0) : 0.0;
    CGFloat hPad = compact ? 2.0 : MIN(8.0, MAX(3.0, floor((self.bounds.size.width - iconW - gap - ceil(txtSz.width)) / 2.0)));
    CGFloat maxTxtW = MAX(0.0, self.bounds.size.width - hPad * 2.0 - iconW - gap);
    CGFloat drawTxtW = MIN(ceil(txtSz.width), maxTxtW);
    CGFloat totalW = iconW + gap + drawTxtW;
    CGFloat x = MAX(hPad, floor((self.bounds.size.width - totalW) * 0.5));
    if (self.symbolTrailing) {
        if (label.length && drawTxtW > 0) {
            CGFloat ty = floor((self.bounds.size.height - txtSz.height) * 0.5) - 0.5;
            [label drawInRect:NSMakeRect(x, ty, drawTxtW, ceil(txtSz.height) + 1)
               withAttributes:attrs];
            x += drawTxtW + gap;
        }
        if (iconImg) {
            CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5);
            [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                       fromRect:NSZeroRect
                      operation:NSCompositingOperationSourceOver
                       fraction:iconAlpha
                 respectFlipped:YES
                          hints:nil];
        }
    } else {
        if (iconImg) {
            CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5);
            [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                       fromRect:NSZeroRect
                      operation:NSCompositingOperationSourceOver
                       fraction:iconAlpha
                 respectFlipped:YES
                          hints:nil];
            x += iconW + gap;
        }
        if (label.length && drawTxtW > 0) {
            CGFloat ty = floor((self.bounds.size.height - txtSz.height) * 0.5) - 0.5;
            [label drawInRect:NSMakeRect(x, ty, drawTxtW, ceil(txtSz.height) + 1)
               withAttributes:attrs];
        }
    }
    [NSGraphicsContext restoreGraphicsState];
}
@end

// CleanShot X-style color swatch dot with crisp outer ring when selected.
@interface ARSwatchButton : NSButton
@property(strong) NSColor *swatchColor;
@property BOOL selectedSwatch;
@end
@implementation ARSwatchButton
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        self.bordered = NO;
        self.title = @"";
    }
    return self;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (void)drawRect:(NSRect)dirty {
    NSColor *c = self.swatchColor ?: arAccentBlue();
    NSRect outer = NSInsetRect(self.bounds, 3.0, 3.0);
    if (self.selectedSwatch) {
        NSBezierPath *ring = [NSBezierPath bezierPathWithOvalInRect:NSInsetRect(outer, 0.85, 0.85)];
        [c setStroke];
        ring.lineWidth = 1.7;
        [ring stroke];
        NSRect inner = NSInsetRect(outer, 3.2, 3.2);
        [c setFill];
        [[NSBezierPath bezierPathWithOvalInRect:inner] fill];
    } else {
        [c setFill];
        [[NSBezierPath bezierPathWithOvalInRect:outer] fill];
        [[NSColor colorWithWhite:0 alpha:0.14] setStroke];
        NSBezierPath *rim = [NSBezierPath bezierPathWithOvalInRect:NSInsetRect(outer, 0.35, 0.35)];
        rim.lineWidth = 0.7;
        [rim stroke];
    }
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
    [arCanvasBg() setFill];
    NSRectFill(self.bounds);
}
@end

@interface ARClientWindow : NSWindow
@property(copy) void (^onFocusSearch)(void);
@property(copy) BOOL (^onKeyNav)(NSEvent *event);
@end
@implementation ARClientWindow
- (void)sendEvent:(NSEvent *)event {
    if (event.type == NSEventTypeKeyDown && self.onKeyNav && self.onKeyNav(event))
        return;
    [super sendEvent:event];
}
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    NSEventModifierFlags mods = event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    NSString *key = event.charactersIgnoringModifiers.lowercaseString;
    if (mods == NSEventModifierFlagCommand) {
        if ([key isEqual:@"w"]) {
            [self performClose:nil];
            return YES;
        }
        if ([key isEqual:@"f"] && self.onFocusSearch) {
            self.onFocusSearch();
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

// Bespoke Craft search bar matching the rounded card system with leading icon, ⌘F hint & clear button.
@interface ARSearchBar : ARStack
@property(strong) NSTextField *field;
@property(strong) NSButton *clearBtn;
@property BOOL focused;
@end
@implementation ARSearchBar
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        CGFloat w = frame.size.width, h = frame.size.height;
        NSImageSymbolConfiguration *cfg =
            [NSImageSymbolConfiguration configurationWithPointSize:12.5 weight:NSFontWeightMedium];
        NSImage *mag = [[NSImage imageWithSystemSymbolName:@"magnifyingglass"
                                  accessibilityDescription:nil] imageWithSymbolConfiguration:cfg];
        NSImageView *icon = [[NSImageView alloc] initWithFrame:NSMakeRect(11, floor((h - 16) * 0.5), 16, 16)];
        icon.image = mag;
        icon.contentTintColor = NSColor.secondaryLabelColor;
        [self addSubview:icon];

        _field = [[NSTextField alloc] initWithFrame:NSMakeRect(32, floor((h - 19) * 0.5) + 0.5, w - 72, 19)];
        _field.bordered = NO;
        _field.drawsBackground = NO;
        _field.focusRingType = NSFocusRingTypeNone;
        _field.font = [NSFont systemFontOfSize:13];
        _field.textColor = NSColor.labelColor;
        _field.lineBreakMode = NSLineBreakByTruncatingTail;
        _field.usesSingleLineMode = YES;
        [self addSubview:_field];

        NSImage *clr = [[NSImage imageWithSystemSymbolName:@"xmark.circle.fill"
                                  accessibilityDescription:nil]
            imageWithSymbolConfiguration:[NSImageSymbolConfiguration
                                             configurationWithPointSize:12.5
                                                                 weight:NSFontWeightRegular]];
        _clearBtn = [[NSButton alloc] initWithFrame:NSMakeRect(w - 28, floor((h - 18) * 0.5), 18, 18)];
        _clearBtn.bordered = NO;
        _clearBtn.title = @"";
        _clearBtn.image = clr;
        _clearBtn.contentTintColor = NSColor.secondaryLabelColor;
        _clearBtn.target = self;
        _clearBtn.action = @selector(clearText:);
        _clearBtn.hidden = YES;
        [self addSubview:_clearBtn];
    }
    return self;
}
- (void)clearText:(id)sender {
    self.field.stringValue = @"";
    [self syncAccessories];
    if ([self.field.delegate respondsToSelector:@selector(controlTextDidChange:)]) {
        [(id<NSControlTextEditingDelegate>)self.field.delegate
            controlTextDidChange:[NSNotification
                                     notificationWithName:NSControlTextDidChangeNotification
                                                   object:self.field]];
    }
    [self.window makeFirstResponder:self.field];
}
- (void)syncAccessories {
    BOOL hasText = self.field.stringValue.length > 0;
    self.clearBtn.hidden = !hasText;
    [self setNeedsDisplay:YES];
}
- (void)mouseDown:(NSEvent *)event {
    [self.window makeFirstResponder:self.field];
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect b = NSInsetRect(self.bounds, 0.75, 1.0);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b xRadius:9.5 yRadius:9.5];
    [NSGraphicsContext saveGraphicsState];
    NSShadow *sh = [NSShadow new];
    sh.shadowBlurRadius = 3.0;
    sh.shadowOffset = NSMakeSize(0, -1.0);
    sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.22 : 0.04];
    [sh set];
    [arCardBg() setFill];
    [path fill];
    [NSGraphicsContext restoreGraphicsState];
    if (self.focused) {
        [[arAccentBlue() colorWithAlphaComponent:0.55] setStroke];
        path.lineWidth = 1.5;
    } else {
        [arCardBorder() setStroke];
        path.lineWidth = 1.0;
    }
    [path stroke];

    // Draw mathematically centered, live appearance-reactive ⌘F keycap when empty
    if (!self.field.stringValue.length) {
        CGFloat kw = 26.0, kh = 18.0;
        NSRect kr = NSMakeRect(self.bounds.size.width - kw - 9.0,
                               floor((self.bounds.size.height - kh) * 0.5), kw, kh);
        NSBezierPath *kp = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(kr, 0.4, 0.4)
                                                           xRadius:4.5
                                                           yRadius:4.5];
        [arSubtleSurface() setFill];
        [kp fill];
        [arCardBorder() setStroke];
        kp.lineWidth = 0.75;
        [kp stroke];
        NSString *hint = @"⌘F";
        NSDictionary *hattrs = @{
            NSFontAttributeName : [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightMedium],
            NSForegroundColorAttributeName : [NSColor.secondaryLabelColor colorWithAlphaComponent:0.78],
        };
        NSSize hsz = [hint sizeWithAttributes:hattrs];
        [hint drawAtPoint:NSMakePoint(floor(kr.origin.x + (kr.size.width - hsz.width) * 0.5),
                                      floor(kr.origin.y + (kr.size.height - hsz.height) * 0.5))
           withAttributes:hattrs];
    }
}
@end

@interface ARRow : NSButton
@property BOOL selectedRow;
@property BOOL cardStyle;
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
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    CGFloat radius = self.cardStyle ? 11.0 : 9.0;
    NSRect b = self.cardStyle ? NSInsetRect(self.bounds, 1.0, 1.5) : NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b
                                                         xRadius:radius
                                                         yRadius:radius];
    if (self.cardStyle) {
        // Elevated session / history card with crisp focus ring when selected (no muddy dark glow)
        [NSGraphicsContext saveGraphicsState];
        if (!self.selectedRow || !dark) {
            NSShadow *sh = [NSShadow new];
            sh.shadowBlurRadius = self.hover ? 5.0 : 3.5;
            sh.shadowOffset = NSMakeSize(0, -1.0);
            sh.shadowColor = [NSColor colorWithRed:0.05 green:0.08 blue:0.18
                                             alpha:dark ? 0.22 : (self.hover ? 0.068 : 0.042)];
            [sh set];
        }
        [arCardBg() setFill];
        [path fill];
        [NSGraphicsContext restoreGraphicsState];

        if (self.selectedRow) {
            [[arAccentBlue() colorWithAlphaComponent:dark ? 0.095 : 0.045] setFill];
            [path fill];
            [[arAccentBlue() colorWithAlphaComponent:dark ? 0.72 : 0.60] setStroke];
            path.lineWidth = 1.5;
            [path stroke];
        } else {
            if (self.hover || self.highlighted) {
                [[NSColor.labelColor colorWithAlphaComponent:dark ? 0.03 : 0.015] setFill];
                [path fill];
            }
            [(self.hover ? arCardBorderHover() : arCardBorder()) setStroke];
            path.lineWidth = 1.0;
            [path stroke];
            // Top micro specular sheen
            [NSGraphicsContext saveGraphicsState];
            [path addClip];
            NSBezierPath *rim = [NSBezierPath bezierPath];
            [rim moveToPoint:NSMakePoint(b.origin.x + 8, b.origin.y + 0.75)];
            [rim lineToPoint:NSMakePoint(NSMaxX(b) - 8, b.origin.y + 0.75)];
            rim.lineWidth = 1.0;
            [[NSColor colorWithWhite:1.0 alpha:dark ? 0.08 : 0.88] setStroke];
            [rim stroke];
            [NSGraphicsContext restoreGraphicsState];
        }
    } else if (self.selectedRow) {
        // Native macOS source-list pill (borderless translucent glass in Dark, crisp frosted white in Light)
        [NSGraphicsContext saveGraphicsState];
        if (!dark) {
            NSShadow *sh = [NSShadow new];
            sh.shadowBlurRadius = 3.5;
            sh.shadowOffset = NSMakeSize(0, -1.0);
            sh.shadowColor = [NSColor colorWithWhite:0 alpha:0.055];
            [sh set];
        }
        [arSidebarActiveBg() setFill];
        [path fill];
        [NSGraphicsContext restoreGraphicsState];
        if (!dark) {
            [arSidebarActiveBorder() setStroke];
            path.lineWidth = 0.85;
            [path stroke];
        }
    } else if (self.hover || self.highlighted) {
        [arHoverSurface() setFill];
        [path fill];
    }
}
@end

// Interactive visual markup canvas for arrows, boxes, step pins, freehand pen, inline text, and security mosaic redaction.
typedef NS_ENUM(NSInteger, ARMarkupTool) {
    ARMarkupToolNone = 0,
    ARMarkupToolArrow = 1,
    ARMarkupToolRect = 2,
    ARMarkupToolPin = 3,
    ARMarkupToolPen = 4,
    ARMarkupToolText = 5,
    ARMarkupToolRedact = 6,
};

// Keep the client and Python masks identical. test_secret_rules_match_native
// checks this pattern before a release. A failed regex may never expose a note.
static NSRegularExpression *arSecretRegex(void) {
    static NSRegularExpression *re;
    static dispatch_once_t once;
    dispatch_once(&once,^{
        NSString *pattern=@"(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,}|glpat-[A-Za-z0-9_-]{18,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{26,}|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\\.eyJ[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{10,}|(?:postgres(?:ql)?|mysql|mongodb(?:\\+srv)?|redis)://[^\\s'\\\"`<>]{6,}|(?i:Bearer\\s+[A-Za-z0-9._=-]{8,})|(?i:\\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|authorization)\\b[\\x22\\x27]?\\s*[:=]\\s*[\\x22\\x27]?(?:Bearer\\s+)?[^\\s\\x22\\x27&;,<>]{4,})|(?i:\\b(?:cookie|set-cookie)\\s*:\\s*[^\\r\\n]+)|-----BEGIN [A-Z ]*PRIVATE KEY-----[\\s\\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\\Z))";
        re=[NSRegularExpression regularExpressionWithPattern:pattern options:0 error:nil];
    });
    return re;
}

static NSString *arRedactedText(NSString *text) {
    if (!text.length) return @"";
    return [arSecretRegex() stringByReplacingMatchesInString:text options:0
        range:NSMakeRange(0,text.length) withTemplate:@"[REDACTED]"] ?: @"[REDACTED]";
}

@interface ARMarkupShape : NSObject
@property ARMarkupTool tool;
@property NSPoint startNorm; // normalized [0..1] in image space (bottom-left origin)
@property NSPoint endNorm;
@property(strong) NSColor *color;
@property NSInteger stepNumber;
@property(copy) NSString *text;
@property(strong) NSMutableArray<NSValue *> *points;
@end
@implementation ARMarkupShape
@end

@interface ARMarkupCanvas : NSView <NSTextFieldDelegate>
@property(strong, nonatomic) NSImage *image;
@property ARMarkupTool tool;
@property(strong) NSColor *strokeColor;
@property(strong) NSMutableArray<ARMarkupShape *> *shapes;
@property(strong) ARMarkupShape *activeShape;
@property(strong) NSTextField *inlineTextEditor;
@property NSPoint pendingTextNorm;
@property(nonatomic) CGFloat zoomScale;
@property(nonatomic) NSPoint panOffset;
@property BOOL isPanning;
@property NSPoint panStartViewPoint;
@property NSPoint panStartOffset;
@property BOOL spacePanHeld;
@property(copy) void (^onChange)(NSUInteger count);
@property(copy) void (^onZoomChange)(CGFloat zoomScale);
- (NSRect)fitImageRect;
- (NSRect)imageDrawRect;
- (BOOL)canPan;
- (void)clampPanOffset;
- (void)setZoomScale:(CGFloat)zoom aroundViewPoint:(NSPoint)anchor;
- (void)zoomIn;
- (void)zoomOut;
- (void)resetZoom;
- (void)commitInlineText;
- (void)cancelInlineText;
- (void)undoLast;
- (void)clearAll;
- (NSImage *)renderedImage;
- (NSImage *)renderedImageMasksOnly:(BOOL)masksOnly;
@end

static const CGFloat kARMarkupMinZoom = 0.5;
static const CGFloat kARMarkupMaxZoom = 8.0;

@implementation ARMarkupCanvas
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _shapes = [NSMutableArray array];
        _tool = ARMarkupToolArrow;
        _strokeColor = [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
        _zoomScale = 1.0;
        _panOffset = NSZeroPoint;
    }
    return self;
}
- (void)setImage:(NSImage *)image {
    _image = image;
    _zoomScale = 1.0;
    _panOffset = NSZeroPoint;
    [self setNeedsDisplay:YES];
    if (self.onZoomChange)
        self.onZoomChange(_zoomScale);
}
- (void)setFrameSize:(NSSize)newSize {
    [super setFrameSize:newSize];
    [self clampPanOffset];
    [self setNeedsDisplay:YES];
}
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return YES;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (BOOL)canPan {
    if (!self.image || self.image.size.width <= 0 || self.image.size.height <= 0)
        return NO;
    NSRect base = [self fitImageRect];
    CGFloat z = _zoomScale > 0 ? _zoomScale : 1.0;
    NSRect stage = NSInsetRect(self.bounds, 12, 12);
    return (base.size.width * z > stage.size.width + 0.5) ||
           (base.size.height * z > stage.size.height + 0.5);
}
- (void)clampPanOffset {
    if (!self.image || self.image.size.width <= 0 || self.image.size.height <= 0) {
        _panOffset = NSZeroPoint;
        return;
    }
    NSRect base = [self fitImageRect];
    CGFloat z = _zoomScale > 0 ? _zoomScale : 1.0;
    CGFloat w = base.size.width * z;
    CGFloat h = base.size.height * z;
    NSRect stage = NSInsetRect(self.bounds, 12, 12);
    CGFloat maxX = w > stage.size.width ? (w - stage.size.width) * 0.5 + 24.0 : 0.0;
    CGFloat maxY = h > stage.size.height ? (h - stage.size.height) * 0.5 + 24.0 : 0.0;
    _panOffset.x = MAX(-maxX, MIN(maxX, _panOffset.x));
    _panOffset.y = MAX(-maxY, MIN(maxY, _panOffset.y));
}
- (void)setPanOffset:(NSPoint)panOffset {
    _panOffset = panOffset;
    [self clampPanOffset];
    [self setNeedsDisplay:YES];
}
- (void)setZoomScale:(CGFloat)zoomScale {
    NSPoint center = NSMakePoint(NSMidX(self.bounds), NSMidY(self.bounds));
    [self setZoomScale:zoomScale aroundViewPoint:center];
}
- (void)setZoomScale:(CGFloat)zoom aroundViewPoint:(NSPoint)anchor {
    [self commitInlineText];
    CGFloat clamped = MAX(kARMarkupMinZoom, MIN(kARMarkupMaxZoom, zoom));
    if (fabs(clamped - 1.0) < 0.015)
        clamped = 1.0;
    CGFloat oldZ = _zoomScale > 0 ? _zoomScale : 1.0;
    NSRect base = [self fitImageRect];
    CGFloat baseCx = NSMidX(base);
    CGFloat baseCy = NSMidY(base);
    CGFloat oldCx = baseCx + _panOffset.x;
    CGFloat oldCy = baseCy + _panOffset.y;
    CGFloat ratio = clamped / oldZ;
    _zoomScale = clamped;
    if (clamped <= 1.0) {
        _panOffset = NSZeroPoint;
    } else {
        _panOffset = NSMakePoint(anchor.x - baseCx - (anchor.x - oldCx) * ratio,
                                 anchor.y - baseCy - (anchor.y - oldCy) * ratio);
        [self clampPanOffset];
    }
    [self.window invalidateCursorRectsForView:self];
    [self setNeedsDisplay:YES];
    if (self.onZoomChange)
        self.onZoomChange(_zoomScale);
}
- (void)zoomIn {
    static const CGFloat stops[] = {0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0};
    CGFloat target = kARMarkupMaxZoom;
    for (size_t i = 0; i < sizeof(stops) / sizeof(stops[0]); i++) {
        if (stops[i] > _zoomScale + 0.02) {
            target = stops[i];
            break;
        }
    }
    [self setZoomScale:target aroundViewPoint:NSMakePoint(NSMidX(self.bounds), NSMidY(self.bounds))];
}
- (void)zoomOut {
    static const CGFloat stops[] = {0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0};
    CGFloat target = kARMarkupMinZoom;
    for (NSInteger i = (NSInteger)(sizeof(stops) / sizeof(stops[0])) - 1; i >= 0; i--) {
        if (stops[i] < _zoomScale - 0.02) {
            target = stops[i];
            break;
        }
    }
    [self setZoomScale:target aroundViewPoint:NSMakePoint(NSMidX(self.bounds), NSMidY(self.bounds))];
}
- (void)resetZoom {
    [self commitInlineText];
    _zoomScale = 1.0;
    _panOffset = NSZeroPoint;
    [self.window invalidateCursorRectsForView:self];
    [self setNeedsDisplay:YES];
    if (self.onZoomChange)
        self.onZoomChange(_zoomScale);
}
- (void)resetCursorRects {
    NSCursor *c;
    if (self.isPanning) {
        c = NSCursor.closedHandCursor;
    } else if ((self.spacePanHeld || self.tool == ARMarkupToolNone) && [self canPan]) {
        c = NSCursor.openHandCursor;
    } else if (self.tool == ARMarkupToolNone) {
        c = NSCursor.arrowCursor;
    } else if (self.tool == ARMarkupToolText) {
        c = NSCursor.IBeamCursor;
    } else {
        c = NSCursor.crosshairCursor;
    }
    [self addCursorRect:self.bounds cursor:c];
}
- (NSRect)fitImageRect {
    if (!self.image || self.image.size.width <= 0 || self.image.size.height <= 0)
        return self.bounds;
    NSRect b = NSInsetRect(self.bounds, 12, 12);
    CGFloat sx = b.size.width / self.image.size.width;
    CGFloat sy = b.size.height / self.image.size.height;
    CGFloat s = MIN(sx, sy);
    CGFloat w = self.image.size.width * s;
    CGFloat h = self.image.size.height * s;
    return NSMakeRect(b.origin.x + (b.size.width - w) * 0.5,
                      b.origin.y + (b.size.height - h) * 0.5, w, h);
}
- (NSRect)imageDrawRect {
    if (!self.image || self.image.size.width <= 0 || self.image.size.height <= 0)
        return self.bounds;
    NSRect base = [self fitImageRect];
    CGFloat z = _zoomScale > 0 ? _zoomScale : 1.0;
    CGFloat w = base.size.width * z;
    CGFloat h = base.size.height * z;
    CGFloat cx = NSMidX(base) + _panOffset.x;
    CGFloat cy = NSMidY(base) + _panOffset.y;
    return NSMakeRect(cx - w * 0.5, cy - h * 0.5, w, h);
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
- (void)commitInlineText {
    if (!self.inlineTextEditor)
        return;
    NSString *txt = [self.inlineTextEditor.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    NSTextField *ed = self.inlineTextEditor;
    self.inlineTextEditor = nil;
    [ed removeFromSuperview];
    if (txt.length) {
        ARMarkupShape *t = [ARMarkupShape new];
        t.tool = ARMarkupToolText;
        t.startNorm = self.pendingTextNorm;
        t.endNorm = self.pendingTextNorm;
        t.color = self.strokeColor ?: [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
        txt=arRedactedText(txt);
        t.text=txt.length>60 ? [txt substringWithRange:[txt rangeOfComposedCharacterSequencesForRange:NSMakeRange(0,60)]] : txt;
        [self.shapes addObject:t];
        [self setNeedsDisplay:YES];
        if (self.onChange)
            self.onChange(self.shapes.count);
    }
}
- (void)cancelInlineText {
    if (!self.inlineTextEditor)
        return;
    NSTextField *ed = self.inlineTextEditor;
    self.inlineTextEditor = nil;
    [ed removeFromSuperview];
}
- (BOOL)control:(NSControl *)control
               textView:(NSTextView *)textView
    doCommandBySelector:(SEL)commandSelector {
    if (control == self.inlineTextEditor) {
        if (commandSelector == @selector(insertNewline:)) {
            if (textView.hasMarkedText)
                return NO;
            [self commitInlineText];
            return YES;
        }
        if (commandSelector == @selector(cancelOperation:)) {
            [self cancelInlineText];
            return YES;
        }
    }
    return NO;
}
- (void)controlTextDidEndEditing:(NSNotification *)note {
    if (note.object == self.inlineTextEditor)
        [self commitInlineText];
}
- (BOOL)acceptsFirstResponder {
    return YES;
}
- (BOOL)resignFirstResponder {
    if (self.spacePanHeld) {
        self.spacePanHeld = NO;
        [self.window invalidateCursorRectsForView:self];
    }
    return [super resignFirstResponder];
}
- (void)keyDown:(NSEvent *)event {
    if (event.keyCode == 49 && !event.isARepeat && !self.inlineTextEditor) {
        self.spacePanHeld = YES;
        [self.window invalidateCursorRectsForView:self];
        return;
    }
    [super keyDown:event];
}
- (void)keyUp:(NSEvent *)event {
    if (event.keyCode == 49) {
        self.spacePanHeld = NO;
        if (self.isPanning)
            self.isPanning = NO;
        [self.window invalidateCursorRectsForView:self];
        return;
    }
    [super keyUp:event];
}
- (void)magnifyWithEvent:(NSEvent *)event {
    if (!self.image)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    CGFloat factor = MAX(0.5, MIN(2.0, 1.0 + event.magnification));
    [self setZoomScale:self.zoomScale * factor aroundViewPoint:p];
}
- (void)smartMagnifyWithEvent:(NSEvent *)event {
    if (!self.image)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    if (fabs(self.zoomScale - 1.0) > 0.05)
        [self resetZoom];
    else
        [self setZoomScale:2.5 aroundViewPoint:p];
}
- (void)scrollWheel:(NSEvent *)event {
    if (!self.image)
        return;
    NSEventModifierFlags mods = event.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
    BOOL zoomMod = (mods & (NSEventModifierFlagCommand | NSEventModifierFlagOption |
                            NSEventModifierFlagControl)) != 0;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    if (zoomMod || !event.hasPreciseScrollingDeltas) {
        CGFloat dy = event.hasPreciseScrollingDeltas ? event.scrollingDeltaY : event.deltaY * 10.0;
        if (fabs(dy) < 0.01)
            return;
        CGFloat factor = exp(dy * (event.hasPreciseScrollingDeltas ? 0.008 : 0.02));
        factor = MAX(0.7, MIN(1.45, factor));
        [self setZoomScale:self.zoomScale * factor aroundViewPoint:p];
        return;
    }
    if ([self canPan]) {
        [self commitInlineText];
        self.panOffset = NSMakePoint(self.panOffset.x + event.scrollingDeltaX,
                                     self.panOffset.y - event.scrollingDeltaY);
    }
}
- (void)beginPanAtEvent:(NSEvent *)event {
    [self commitInlineText];
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    self.isPanning = YES;
    self.panStartViewPoint = p;
    self.panStartOffset = self.panOffset;
    [self.window invalidateCursorRectsForView:self];
    [NSCursor.closedHandCursor set];
}
- (void)updatePanAtEvent:(NSEvent *)event {
    if (!self.isPanning)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    self.panOffset = NSMakePoint(self.panStartOffset.x + (p.x - self.panStartViewPoint.x),
                                 self.panStartOffset.y + (p.y - self.panStartViewPoint.y));
}
- (void)endPan {
    if (!self.isPanning)
        return;
    self.isPanning = NO;
    [self.window invalidateCursorRectsForView:self];
}
- (void)rightMouseDown:(NSEvent *)event {
    if ([self canPan]) {
        [self beginPanAtEvent:event];
        return;
    }
    [super rightMouseDown:event];
}
- (void)rightMouseDragged:(NSEvent *)event {
    if (self.isPanning) {
        [self updatePanAtEvent:event];
        return;
    }
    [super rightMouseDragged:event];
}
- (void)rightMouseUp:(NSEvent *)event {
    if (self.isPanning) {
        [self endPan];
        return;
    }
    [super rightMouseUp:event];
}
- (void)otherMouseDown:(NSEvent *)event {
    if ([self canPan]) {
        [self beginPanAtEvent:event];
        return;
    }
    [super otherMouseDown:event];
}
- (void)otherMouseDragged:(NSEvent *)event {
    if (self.isPanning) {
        [self updatePanAtEvent:event];
        return;
    }
    [super otherMouseDragged:event];
}
- (void)otherMouseUp:(NSEvent *)event {
    if (self.isPanning) {
        [self endPan];
        return;
    }
    [super otherMouseUp:event];
}
- (void)mouseDown:(NSEvent *)event {
    [self commitInlineText];
    if (!self.image)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    if (self.tool == ARMarkupToolNone && event.clickCount == 2) {
        if (fabs(self.zoomScale - 1.0) > 0.05)
            [self resetZoom];
        else
            [self setZoomScale:2.5 aroundViewPoint:p];
        return;
    }
    if ((self.spacePanHeld || self.tool == ARMarkupToolNone) && [self canPan]) {
        [self.window makeFirstResponder:self];
        [self beginPanAtEvent:event];
        return;
    }
    if (self.tool == ARMarkupToolNone)
        return;
    if (!NSPointInRect(p, NSInsetRect([self imageDrawRect], -10, -10)))
        return;
    if (self.tool != ARMarkupToolText)
        [self.window makeFirstResponder:self];
    NSPoint norm = [self normFromViewPoint:p];
    if (self.tool == ARMarkupToolText) {
        self.pendingTextNorm = norm;
        CGFloat ew = 144, eh = 26;
        CGFloat ex = MAX(8, MIN(p.x - ew * 0.5, self.bounds.size.width - ew - 8));
        CGFloat ey = MAX(8, MIN(p.y - eh * 0.5, self.bounds.size.height - eh - 8));
        NSTextField *ed = [[NSTextField alloc] initWithFrame:NSMakeRect(ex, ey, ew, eh)];
        ed.font = [NSFont systemFontOfSize:12 weight:NSFontWeightSemibold];
        ed.textColor = NSColor.whiteColor;
        ed.backgroundColor =
            self.strokeColor ?: [NSColor colorWithRed:0.937 green:0.267 blue:0.267 alpha:1.0];
        ed.drawsBackground = YES;
        ed.bordered = NO;
        ed.focusRingType = NSFocusRingTypeNone;
        ed.alignment = NSTextAlignmentCenter;
        ed.placeholderString = arUseEnglish() ? @"Label…" : @"输入标注文字…";
        ed.wantsLayer = YES;
        ed.layer.cornerRadius = 6;
        ed.layer.borderWidth = 1.5;
        ed.layer.borderColor = NSColor.whiteColor.CGColor;
        ed.delegate = self;
        [self addSubview:ed];
        self.inlineTextEditor = ed;
        [self.window makeFirstResponder:ed];
        return;
    }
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
    if (self.isPanning) {
        [self updatePanAtEvent:event];
        return;
    }
    if (!self.activeShape)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSRect ir = [self imageDrawRect];
    NSPoint norm = [self normFromViewPoint:p];
    self.activeShape.endNorm = norm;
    if (self.activeShape.tool == ARMarkupToolPen) {
        NSPoint last = [self.activeShape.points.lastObject pointValue];
        CGFloat viewDist = hypot((norm.x - last.x) * ir.size.width,
                                 (norm.y - last.y) * ir.size.height);
        if (viewDist > 2.0)
            [self.activeShape.points addObject:[NSValue valueWithPoint:norm]];
    }
    [self setNeedsDisplay:YES];
}
- (void)mouseUp:(NSEvent *)event {
    if (self.isPanning) {
        [self endPan];
        return;
    }
    if (!self.activeShape)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSRect ir = [self imageDrawRect];
    NSPoint norm = [self normFromViewPoint:p];
    self.activeShape.endNorm = norm;
    BOOL keep = NO;
    if (self.activeShape.tool == ARMarkupToolPen) {
        [self.activeShape.points addObject:[NSValue valueWithPoint:norm]];
        keep = self.activeShape.points.count >= 2;
    } else {
        CGFloat dx = fabs(self.activeShape.endNorm.x - self.activeShape.startNorm.x);
        CGFloat dy = fabs(self.activeShape.endNorm.y - self.activeShape.startNorm.y);
        CGFloat viewDist = hypot(dx * ir.size.width, dy * ir.size.height);
        keep = viewDist > 5.0 || hypot(dx, dy) > 0.015;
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
        NSBezierPath *clip = [NSBezierPath bezierPathWithRect:NSInsetRect(r, -1, -1)];
        [clip addClip];
        // Irreversible 2-tone security mosaic tiles (100% destroys underlying PII pixels).
        NSColor *dark = [NSColor colorWithRed:0.094 green:0.098 blue:0.114 alpha:1.0];
        NSColor *mid = [NSColor colorWithRed:0.165 green:0.173 blue:0.196 alpha:1.0];
        [dark setFill];
        NSRectFill(NSInsetRect(r, -1, -1));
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
    if (s.tool == ARMarkupToolText && s.text.length) {
        NSFont *font = [NSFont systemFontOfSize:MAX(11.5, 12.5 * scale) weight:NSFontWeightBold];
        NSDictionary *attrs = @{
            NSFontAttributeName : font,
            NSForegroundColorAttributeName : NSColor.whiteColor,
        };
        NSSize sz = [s.text sizeWithAttributes:attrs];
        CGFloat padX = 8.0 * scale, padY = 4.0 * scale;
        CGFloat bw = sz.width + padX * 2, bh = sz.height + padY * 2;
        CGFloat bx = MAX(ir.origin.x + 2 * scale,
                         MIN(a.x - bw * 0.5, NSMaxX(ir) - bw - 2 * scale));
        CGFloat by = MAX(ir.origin.y + 2 * scale,
                         MIN(a.y - bh * 0.5, NSMaxY(ir) - bh - 2 * scale));
        NSRect pillRect = NSMakeRect(bx, by, bw, bh);
        NSBezierPath *pill = [NSBezierPath bezierPathWithRoundedRect:pillRect
                                                             xRadius:6.0 * scale
                                                             yRadius:6.0 * scale];
        [accent setFill];
        [pill fill];
        [NSColor.whiteColor setStroke];
        pill.lineWidth = MAX(1.2, 1.4 * scale);
        [pill stroke];
        [s.text drawAtPoint:NSMakePoint(bx + padX, by + padY - font.descender * 0.15)
             withAttributes:attrs];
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
static NSColor *arDotGridPatternColor(BOOL dark) {
    static NSColor *lightPat = nil, *darkPat = nil;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
      NSImage * (^makeTile)(BOOL) = ^NSImage *(BOOL isDark) {
        return [NSImage imageWithSize:NSMakeSize(16, 16)
                              flipped:NO
                       drawingHandler:^BOOL(NSRect r) {
                         [[NSColor colorWithWhite:(isDark ? 1.0 : 0.0)
                                            alpha:(isDark ? 0.11 : 0.058)] setFill];
                         NSRectFillUsingOperation(NSMakeRect(12, 12, 1.25, 1.25),
                                                  NSCompositingOperationSourceOver);
                         return YES;
                       }];
      };
      lightPat = [NSColor colorWithPatternImage:makeTile(NO)];
      darkPat = [NSColor colorWithPatternImage:makeTile(YES)];
    });
    return dark ? darkPat : lightPat;
}

- (void)drawRect:(NSRect)dirtyRect {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect stageRect = NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *stagePath = [NSBezierPath bezierPathWithRoundedRect:stageRect xRadius:10.0 yRadius:10.0];
    [NSGraphicsContext saveGraphicsState];
    [stagePath addClip];
    [arStageBg() setFill];
    NSRectFill(self.bounds);
    // Cached 16x16 pattern fill (1 CoreGraphics call instead of 750+ per drag frame)
    [arDotGridPatternColor(dark) setFill];
    NSRectFillUsingOperation(self.bounds, NSCompositingOperationSourceOver);
    if (self.image) {
        NSRect ir = [self imageDrawRect];
        [NSGraphicsContext saveGraphicsState];
        NSShadow *sh = [NSShadow new];
        sh.shadowBlurRadius = 14.0;
        sh.shadowOffset = NSMakeSize(0, -4);
        sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.36 : 0.18];
        [sh set];
        [arCardBg() setFill];
        [[NSBezierPath bezierPathWithRoundedRect:ir xRadius:6 yRadius:6] fill];
        [NSGraphicsContext restoreGraphicsState];

        [NSGraphicsContext saveGraphicsState];
        [[NSBezierPath bezierPathWithRoundedRect:ir xRadius:6 yRadius:6] addClip];
        [self.image drawInRect:ir
                      fromRect:NSZeroRect
                     operation:NSCompositingOperationSourceOver
                      fraction:1.0];
        CGFloat baseW = [self fitImageRect].size.width;
        CGImageRef cg = [self.image CGImageForProposedRect:NULL context:nil hints:nil];
        CGFloat pxW = cg ? (CGFloat)CGImageGetWidth(cg) : self.image.size.width;
        CGFloat exportScale = MAX(1.0, MIN(3.0, pxW / MAX(1.0, baseW)));
        CGFloat screenScale = MAX(MIN(1.0, self.zoomScale), exportScale * (ir.size.width / MAX(1.0, pxW)));
        for (ARMarkupShape *s in self.shapes)
            [ARMarkupCanvas drawShape:s inRect:ir lineScale:screenScale];
        if (self.activeShape)
            [ARMarkupCanvas drawShape:self.activeShape inRect:ir lineScale:screenScale];
        [NSGraphicsContext restoreGraphicsState];

        [[NSColor.labelColor colorWithAlphaComponent:dark ? 0.16 : 0.09] setStroke];
        NSBezierPath *rim = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(ir, 0.5, 0.5)
                                                            xRadius:6
                                                            yRadius:6];
        rim.lineWidth = 1.0;
        [rim stroke];
    }
    [NSGraphicsContext restoreGraphicsState];
    [arCardBorder() setStroke];
    stagePath.lineWidth = 1.0;
    [stagePath stroke];
}
- (NSImage *)renderedImage {
    return [self renderedImageMasksOnly:NO];
}
- (NSImage *)renderedImageMasksOnly:(BOOL)masksOnly {
    if (!self.image || !self.shapes.count)
        return self.image;
    CGImageRef cg = [self.image CGImageForProposedRect:NULL context:nil hints:nil];
    NSInteger pxW = cg ? (NSInteger)CGImageGetWidth(cg) : (NSInteger)round(self.image.size.width);
    NSInteger pxH = cg ? (NSInteger)CGImageGetHeight(cg) : (NSInteger)round(self.image.size.height);
    if (pxW <= 0 || pxH <= 0)
        return nil;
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
        return nil;
    NSRect canvasRect = NSMakeRect(0, 0, pxW, pxH);
    CGFloat scale = MAX(1.0, MIN(3.0, (CGFloat)pxW / MAX(1.0, [self fitImageRect].size.width)));
    NSGraphicsContext *ctx = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
    if (!ctx) return nil;
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext.currentContext = ctx;
    [self.image drawInRect:canvasRect
                  fromRect:NSZeroRect
                 operation:NSCompositingOperationCopy
                  fraction:1.0];
    for (ARMarkupShape *s in self.shapes)
        if (s.tool == ARMarkupToolRedact || !masksOnly)
            [ARMarkupCanvas drawShape:s inRect:canvasRect lineScale:scale];
    [NSGraphicsContext restoreGraphicsState];
    NSImage *out = [[NSImage alloc] initWithSize:NSMakeSize(pxW, pxH)];
    [out addRepresentation:rep];
    return out;
}
@end

// Interactive Before/After visual verification slider + Diff Heatmap canvas.
@interface ARCompareView : NSView
@property(strong) NSImage *beforeImage;
@property(strong) NSImage *afterImage;
@property(strong) NSImage *diffImage;
@property(nonatomic) CGFloat splitPos;
@property BOOL showDiff;
@end
@implementation ARCompareView
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _splitPos = 0.5;
        [self setAccessibilityElement:YES];
        self.accessibilityRole=NSAccessibilitySliderRole;
        self.accessibilityLabel=L(@"修改前后对比", @"Before and after comparison");
        self.accessibilityHelp=L(@"方向键移动分界线，空格切换两侧。", @"Use arrows to move the divider and Space to switch sides.");
        self.accessibilityMinValue=@0;
        self.accessibilityMaxValue=@100;
        self.accessibilityValue=@50;
    }
    return self;
}
- (void)setSplitPos:(CGFloat)pos {
    _splitPos=MIN(1,MAX(0,pos));
    self.accessibilityValue=@(lround(_splitPos*100));
    [self setNeedsDisplay:YES];
}
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)accessibilityPerformIncrement {
    if (self.showDiff) return NO;
    self.splitPos+=.05;
    return YES;
}
- (BOOL)accessibilityPerformDecrement {
    if (self.showDiff) return NO;
    self.splitPos-=.05;
    return YES;
}
- (void)keyDown:(NSEvent *)e {
    if (self.showDiff) { [super keyDown:e]; return; }
    CGFloat step=(e.modifierFlags & NSEventModifierFlagShift) ? .1 : .02;
    switch (e.keyCode) {
        case kVK_LeftArrow: self.splitPos-=step; break;
        case kVK_RightArrow: self.splitPos+=step; break;
        case kVK_Home: self.splitPos=0; break;
        case kVK_End: self.splitPos=1; break;
        case kVK_Space: self.splitPos=self.splitPos>=.5 ? 0 : 1; break;
        default: [super keyDown:e];
    }
}
- (BOOL)acceptsFirstMouse:(NSEvent *)event {
    return YES;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (void)resetCursorRects {
    [self addCursorRect:self.bounds
                 cursor:self.showDiff ? NSCursor.arrowCursor : NSCursor.resizeLeftRightCursor];
}
- (NSRect)imageFitRect {
    NSImage *ref = self.afterImage ?: self.beforeImage;
    if (!ref || ref.size.width <= 0 || ref.size.height <= 0)
        return NSInsetRect(self.bounds, 12, 12);
    NSRect b = NSInsetRect(self.bounds, 14, 14);
    CGFloat s = MIN(b.size.width / ref.size.width, b.size.height / ref.size.height);
    CGFloat w = ref.size.width * s, h = ref.size.height * s;
    return NSMakeRect(b.origin.x + (b.size.width - w) * 0.5,
                      b.origin.y + (b.size.height - h) * 0.5, w, h);
}
- (void)updateSplitFromEvent:(NSEvent *)event {
    if (self.showDiff)
        return;
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    NSRect ir = [self imageFitRect];
    if (ir.size.width <= 1)
        return;
    self.splitPos = MIN(0.96, MAX(0.04, (p.x - ir.origin.x) / ir.size.width));
    [self setNeedsDisplay:YES];
}
- (void)mouseDown:(NSEvent *)event {
    [self.window makeFirstResponder:self];
    [self updateSplitFromEvent:event];
}
- (void)mouseDragged:(NSEvent *)event {
    [self updateSplitFromEvent:event];
}
- (void)drawLabel:(NSString *)txt atPoint:(NSPoint)pt {
    NSFont *f = [NSFont systemFontOfSize:10.5 weight:NSFontWeightSemibold];
    NSDictionary *attrs = @{NSFontAttributeName : f, NSForegroundColorAttributeName : NSColor.whiteColor};
    NSSize sz = [txt sizeWithAttributes:attrs];
    NSRect pill = NSMakeRect(pt.x, pt.y, sz.width + 14, 20);
    [[NSColor colorWithRed:0.06 green:0.08 blue:0.12 alpha:0.78] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:pill xRadius:6 yRadius:6] fill];
    [txt drawAtPoint:NSMakePoint(pill.origin.x + 7, pill.origin.y + (20 - sz.height) * 0.5)
      withAttributes:attrs];
}
- (void)drawRect:(NSRect)dirtyRect {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect stageRect = NSInsetRect(self.bounds, 0.5, 0.5);
    NSBezierPath *stagePath = [NSBezierPath bezierPathWithRoundedRect:stageRect xRadius:10.0 yRadius:10.0];
    [NSGraphicsContext saveGraphicsState];
    [stagePath addClip];
    [arStageBg() setFill];
    NSRectFill(self.bounds);
    [arDotGridPatternColor(dark) setFill];
    NSRectFillUsingOperation(self.bounds, NSCompositingOperationSourceOver);

    NSRect ir = [self imageFitRect];
    [NSGraphicsContext saveGraphicsState];
    NSShadow *sh = [NSShadow new];
    sh.shadowBlurRadius = 14.0;
    sh.shadowOffset = NSMakeSize(0, -4);
    sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.36 : 0.18];
    [sh set];
    [arCardBg() setFill];
    [[NSBezierPath bezierPathWithRoundedRect:ir xRadius:7 yRadius:7] fill];
    [NSGraphicsContext restoreGraphicsState];

    [NSGraphicsContext saveGraphicsState];
    [[NSBezierPath bezierPathWithRoundedRect:ir xRadius:7 yRadius:7] addClip];
    if (self.showDiff && self.diffImage) {
        [self.diffImage drawInRect:ir
                          fromRect:NSZeroRect
                         operation:NSCompositingOperationSourceOver
                          fraction:1.0];
    } else {
        if (self.afterImage) {
            [self.afterImage drawInRect:ir
                               fromRect:NSZeroRect
                              operation:NSCompositingOperationSourceOver
                               fraction:1.0];
        }
        CGFloat splitX = round(ir.origin.x + ir.size.width * self.splitPos);
        if (self.beforeImage) {
            [NSGraphicsContext saveGraphicsState];
            NSRectClip(NSMakeRect(ir.origin.x, ir.origin.y, splitX - ir.origin.x, ir.size.height));
            [self.beforeImage drawInRect:ir
                                fromRect:NSZeroRect
                               operation:NSCompositingOperationSourceOver
                                fraction:1.0];
            [NSGraphicsContext restoreGraphicsState];
        }
        // Crisp single 2pt white divider with soft drop shadow (never double-line railroad seam)
        [NSGraphicsContext saveGraphicsState];
        NSShadow *lsh = [NSShadow new];
        lsh.shadowBlurRadius = 4.5;
        lsh.shadowOffset = NSMakeSize(0, 0);
        lsh.shadowColor = [NSColor colorWithWhite:0 alpha:0.38];
        [lsh set];
        NSBezierPath *line = [NSBezierPath bezierPath];
        [line moveToPoint:NSMakePoint(splitX, ir.origin.y)];
        [line lineToPoint:NSMakePoint(splitX, NSMaxY(ir))];
        line.lineWidth = 2.0;
        [NSColor.whiteColor setStroke];
        [line stroke];
        [NSGraphicsContext restoreGraphicsState];

        // Compact frosted white circular drag handle with crisp dark chevrons
        CGFloat cy = NSMidY(ir);
        NSRect knob = NSMakeRect(splitX - 11, cy - 11, 22, 22);
        [NSGraphicsContext saveGraphicsState];
        NSShadow *ksh = [NSShadow new];
        ksh.shadowBlurRadius = 6.0;
        ksh.shadowOffset = NSMakeSize(0, -1.5);
        ksh.shadowColor = [NSColor colorWithWhite:0 alpha:0.28];
        [ksh set];
        [[NSColor colorWithWhite:1.0 alpha:0.96] setFill];
        NSBezierPath *ko = [NSBezierPath bezierPathWithOvalInRect:knob];
        [ko fill];
        [NSGraphicsContext restoreGraphicsState];
        [[NSColor colorWithWhite:0 alpha:0.12] setStroke];
        ko.lineWidth = 0.85;
        [ko stroke];
        NSDictionary *ka = @{
            NSFontAttributeName : [NSFont systemFontOfSize:10.5 weight:NSFontWeightBold],
            NSForegroundColorAttributeName : [NSColor colorWithRed:0.10 green:0.13 blue:0.18 alpha:1.0],
        };
        NSSize ksz = [@"↔" sizeWithAttributes:ka];
        [@"↔" drawAtPoint:NSMakePoint(splitX - ksz.width * 0.5, cy - ksz.height * 0.5)
           withAttributes:ka];
    }
    [NSGraphicsContext restoreGraphicsState];

    [[NSColor.labelColor colorWithAlphaComponent:dark ? 0.16 : 0.10] setStroke];
    NSBezierPath *rim = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(ir, 0.5, 0.5)
                                                        xRadius:7
                                                        yRadius:7];
    rim.lineWidth = 1.0;
    [rim stroke];

    if (self.showDiff && self.diffImage) {
        [self drawLabel:(arUseEnglish() ? @"Diff Heatmap" : @"Diff 热图")
                atPoint:NSMakePoint(ir.origin.x + 8, NSMaxY(ir) - 28)];
    } else {
        NSString *beforeLbl = arUseEnglish() ? @"Before" : @"修改前";
        NSString *afterLbl = arUseEnglish() ? @"After" : @"修改后";
        NSFont *lf = [NSFont systemFontOfSize:10.5 weight:NSFontWeightSemibold];
        CGFloat afterW = ceil([afterLbl sizeWithAttributes:@{NSFontAttributeName : lf}].width) + 14;
        [self drawLabel:beforeLbl atPoint:NSMakePoint(ir.origin.x + 8, NSMaxY(ir) - 28)];
        [self drawLabel:afterLbl atPoint:NSMakePoint(NSMaxX(ir) - afterW - 8, NSMaxY(ir) - 28)];
    }
    [NSGraphicsContext restoreGraphicsState];
    [arCardBorder() setStroke];
    stagePath.lineWidth = 1.0;
    [stagePath stroke];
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
    NSImage *out = [[NSImage alloc] initWithCGImage:sub
                                               size:NSMakeSize(CGImageGetWidth(sub),
                                                               CGImageGetHeight(sub))];
    CGImageRelease(sub);
    return out;
}

// Appearance-aware rounded pill / keycap with optional leading SF Symbol and true centering.
@interface ARPillView : NSView
@property(copy) NSString *text;
@property(copy) NSString *symbolName;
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
    if (!self.text.length && !self.symbolName.length)
        return;
    NSColor *fg = self.fgColor ?: NSColor.labelColor;
    NSFont *font = self.font ?: [NSFont systemFontOfSize:11 weight:NSFontWeightSemibold];
    NSImage *iconImg = nil;
    if (self.symbolName.length) {
        NSImageSymbolConfiguration *cfg =
            [NSImageSymbolConfiguration configurationWithPointSize:MAX(9.0, font.pointSize - 0.5)
                                                            weight:NSFontWeightMedium];
        NSImage *raw = [[NSImage imageWithSystemSymbolName:self.symbolName
                                  accessibilityDescription:nil] imageWithSymbolConfiguration:cfg];
        if (raw) {
            iconImg = [raw copy];
            [iconImg lockFocus];
            [fg set];
            NSRectFillUsingOperation(NSMakeRect(0, 0, iconImg.size.width, iconImg.size.height),
                                     NSCompositingOperationSourceAtop);
            [iconImg unlockFocus];
        }
    }
    NSMutableParagraphStyle *ps = [NSMutableParagraphStyle new];
    ps.alignment = iconImg ? NSTextAlignmentLeft : NSTextAlignmentCenter;
    ps.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *attrs = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : fg,
        NSParagraphStyleAttributeName : ps,
    };
    NSSize sz = self.text.length ? [self.text sizeWithAttributes:attrs] : NSZeroSize;
    CGFloat y = floor((self.bounds.size.height - sz.height) * 0.5);
    if (iconImg) {
        CGFloat gap = self.text.length ? 3.5 : 0.0;
        CGFloat availW = MAX(4, self.bounds.size.width - 12);
        CGFloat textW = MIN(ceil(sz.width), MAX(4, availW - iconImg.size.width - gap));
        CGFloat totalW = iconImg.size.width + gap + textW;
        CGFloat x = MAX(6.0, floor((self.bounds.size.width - totalW) * 0.5));
        CGFloat iy = floor((self.bounds.size.height - iconImg.size.height) * 0.5);
        [iconImg drawInRect:NSMakeRect(x, iy, iconImg.size.width, iconImg.size.height)
                   fromRect:NSZeroRect
                  operation:NSCompositingOperationSourceOver
                   fraction:1.0
             respectFlipped:YES
                      hints:nil];
        if (self.text.length) {
            [self.text drawInRect:NSMakeRect(x + iconImg.size.width + gap, y, textW, ceil(sz.height))
                   withAttributes:attrs];
        }
    } else {
        [self.text drawInRect:NSMakeRect(6, y, MAX(4, self.bounds.size.width - 12), ceil(sz.height))
               withAttributes:attrs];
    }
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
static inline NSString *L(NSString *zh, NSString *en);
static ARActionButton *actionBtn(NSView *view, NSString *text, NSRect frame, id owner, SEL action,
                                 ARBtnStyle style, NSString *symbol) {
    ARActionButton *btn = [[ARActionButton alloc] initWithFrame:frame];
    btn.title = text ?: @"";
    btn.target = owner;
    btn.action = action;
    btn.btnStyle = style;
    btn.symbolName = symbol;
    if (!text.length && symbol.length) {
        NSDictionary *labels = @{@"trash":L(@"删除",@"Delete"), @"arrow.uturn.backward":L(@"撤销",@"Undo"),
            @"photo.on.rectangle":L(@"复制图片",@"Copy image"), @"xmark":L(@"关闭",@"Close"),
            @"chevron.down":L(@"展开选择",@"Show choices"), @"arrow.clockwise":L(@"刷新",@"Refresh")};
        btn.accessibilityLabel = labels[symbol] ?: symbol;
    }
    [view addSubview:btn];
    return btn;
}
static NSButton *control(NSView *view, NSString *text, NSRect frame, id owner, SEL action) {
    return actionBtn(view, text, frame, owner, action, ARBtnSecondary, nil);
}
static ARCardView *cardBox(NSView *parent, NSRect frame) {
    ARCardView *c = [[ARCardView alloc] initWithFrame:frame];
    [parent addSubview:c];
    return c;
}
static ARBadgeIcon *iconBadge(NSView *parent, NSString *symbol, NSColor *tint, NSRect frame) {
    ARBadgeIcon *b = [[ARBadgeIcon alloc] initWithFrame:frame];
    b.symbolName = symbol;
    b.tintColor = tint;
    [parent addSubview:b];
    return b;
}

static ARBadgeIcon *agentIconBadge(NSView *parent, NSString *agentKey, NSString *appPath,
                                   NSString *fallbackSymbol, NSRect frame) {
    ARBadgeIcon *b = [[ARBadgeIcon alloc] initWithFrame:frame];
    NSImage *real = arAgentBrandImage(agentKey, appPath, MAX(frame.size.width, frame.size.height));
    if (real) {
        b.customImage = real;
    } else {
        b.symbolName = fallbackSymbol;
        b.tintColor = arAgentTint(agentKey);
    }
    [parent addSubview:b];
    return b;
}
static NSView *hairline(NSView *parent, CGFloat x, CGFloat y, CGFloat w) {
    ARDynamicBox *line = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(x, y, w, 1)];
    line.bgColor = arHairlineColor();
    [parent addSubview:line];
    return line;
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
    scroll.scrollerStyle = NSScrollerStyleOverlay;
    scroll.documentView =
        [[ARStack alloc] initWithFrame:NSMakeRect(0, 0, frame.size.width, frame.size.height)];
    [parent addSubview:scroll];
    return scroll;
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

// --- Tactile macOS Haptic Feedback ---
static void arHaptic(NSHapticFeedbackPattern pattern) {
    [NSHapticFeedbackManager.defaultPerformer
        performFeedbackPattern:pattern
               performanceTime:NSHapticFeedbackPerformanceTimeNow];
}

// --- Recent Receivers (1-click quick-switch in compose modal & menu bar) ---
static NSString *const ARRecentReceiversKey = @"AR.recentReceivers.v1";
static NSArray<NSDictionary *> *arLoadRecentReceivers(void) {
    NSArray *arr = [NSUserDefaults.standardUserDefaults arrayForKey:ARRecentReceiversKey];
    return [arr isKindOfClass:NSArray.class] ? arr : @[];
}
static void arRecordRecentReceiver(NSString *target, NSString *label, NSString *agent,
                                   NSString *session, NSString *folder) {
    if (!target.length || !label.length || [agent hasPrefix:@"online:"]) return;
    if ([target hasPrefix:@"{"]) {
        id cfg=[NSJSONSerialization JSONObjectWithData:[target dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
        if (![cfg isKindOfClass:NSDictionary.class] || [cfg[@"agent"] isEqual:@"inbox"]) return;
        if (!agent.length) agent=cfg[@"agent"];
        if (!session.length) session=cfg[@"session_id"];
        if (!folder.length) folder=cfg[@"project"];
    } else {
        if (!agent.length) agent=@"t3";
        if (!session.length) session=target;
        for (NSDictionary *item in arLoadRecentReceivers())
            if ([item isKindOfClass:NSDictionary.class] && [item[@"target"] isEqual:target] && !folder.length)
                folder=item[@"folder"];
    }
    NSMutableArray<NSDictionary *> *list = [NSMutableArray array];
    [list addObject:@{
        @"target" : target,
        @"label" : label,
        @"agent" : agent ?: @"",
        @"session" : session ?: @"",
        @"folder" : folder ?: @"",
    }];
    for (id item in arLoadRecentReceivers()) {
        if (![item isKindOfClass:NSDictionary.class])
            continue;
        if ([item[@"target"] isEqual:target])
            continue;
        [list addObject:item];
        if (list.count >= 6)
            break;
    }
    [NSUserDefaults.standardUserDefaults setObject:list forKey:ARRecentReceiversKey];
}

// --- Pinned Favorite Sessions ---
static NSString *const ARPinnedSessionsKey = @"AR.pinnedSessions.v1";
static NSArray<NSString *> *arPinnedSessions(void) {
    NSArray *arr = [NSUserDefaults.standardUserDefaults arrayForKey:ARPinnedSessionsKey];
    return [arr isKindOfClass:NSArray.class] ? arr : @[];
}
static BOOL arIsSessionPinned(NSString *pinKey) {
    return pinKey.length && [arPinnedSessions() containsObject:pinKey];
}
static BOOL arTogglePinnedSession(NSString *pinKey) {
    if (!pinKey.length)
        return NO;
    NSMutableArray<NSString *> *list = [arPinnedSessions() mutableCopy];
    BOOL pinned = NO;
    if ([list containsObject:pinKey]) {
        [list removeObject:pinKey];
    } else {
        [list insertObject:pinKey atIndex:0];
        if (list.count > 24)
            [list removeLastObject];
        pinned = YES;
    }
    [NSUserDefaults.standardUserDefaults setObject:list forKey:ARPinnedSessionsKey];
    return pinned;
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
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        self.bordered = NO;
    }
    return self;
}
- (BOOL)acceptsFirstResponder {
    return YES;
}
- (BOOL)mouseDownCanMoveWindow {
    return NO;
}
- (void)refreshTitle {
    self.title = self.recordingHotkey
                     ? L(@"请按组合键…", @"Press keys…")
                     : arHotkeySummary(self.currentKeyCode, self.currentMods);
    [self setNeedsDisplay:YES];
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = arIsDarkAppearance(self.effectiveAppearance);
    NSRect b = NSInsetRect(self.bounds, 0.75, 1.0);
    NSBezierPath *path = [NSBezierPath bezierPathWithRoundedRect:b xRadius:7.5 yRadius:7.5];
    if (self.recordingHotkey) {
        [[arAccentBlue() colorWithAlphaComponent:0.12] setFill];
        [path fill];
        [arAccentBlue() setStroke];
        path.lineWidth = 1.5;
        [path stroke];
    } else {
        // Tactile Magic Keyboard keycap surface
        [NSGraphicsContext saveGraphicsState];
        NSShadow *sh = [NSShadow new];
        sh.shadowBlurRadius = 1.5;
        sh.shadowOffset = NSMakeSize(0, -0.75);
        sh.shadowColor = [NSColor colorWithWhite:0 alpha:dark ? 0.28 : 0.065];
        [sh set];
        [arSubtleSurface() setFill];
        [path fill];
        [NSGraphicsContext restoreGraphicsState];
        [arCardBorder() setStroke];
        path.lineWidth = 1.0;
        [path stroke];
    }
    NSString *text = self.title ?: @"";
    NSFont *font = self.recordingHotkey
                       ? [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium]
                       : [NSFont monospacedSystemFontOfSize:12 weight:NSFontWeightSemibold];
    NSColor *fg = self.recordingHotkey ? arAccentBlue() : NSColor.labelColor;
    NSDictionary *attrs = @{
        NSFontAttributeName : font,
        NSForegroundColorAttributeName : fg,
        NSKernAttributeName : self.recordingHotkey ? @0.0 : @2.0,
    };
    NSSize sz = [text sizeWithAttributes:attrs];
    [text drawAtPoint:NSMakePoint(floor((self.bounds.size.width - sz.width) * 0.5) + (self.recordingHotkey ? 0.0 : 1.0),
                                  floor((self.bounds.size.height - sz.height) * 0.5) - 0.5)
       withAttributes:attrs];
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
        return nil;
    CGImageRef cg = [img CGImageForProposedRect:NULL context:nil hints:nil];
    if (!cg)
        return nil;
    NSRegularExpression *re=arSecretRegex();
    if (!re)
        return nil;
    VNRecognizeTextRequest *req = [[VNRecognizeTextRequest alloc] initWithCompletionHandler:nil];
    req.recognitionLevel = VNRequestTextRecognitionLevelFast;
    req.usesLanguageCorrection = NO;
    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:cg options:@{}];
    NSError *err = nil;
    if (![handler performRequests:@[ req ] error:&err] || err)
        return nil;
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
