// Isolated settings flow using the native window and synthetic session metadata.
#define main desktopMain
#import "../agentreview/Desktop.m"
#undef main

@interface DemoClient : Desk
@property NSUInteger selectionModes;
@end
@implementation DemoClient
- (BOOL)ensureScreenPermission {
    return YES;
}
- (NSRect)selectRegionForApp:(NSRunningApplication *)targetApp
                        info:(NSMutableDictionary *)info
                  allowHover:(BOOL)allowHover {
    if (self.client.isVisible)
        exit(47);
    if ([self applicationShouldHandleReopen:NSApp hasVisibleWindows:NO] || self.client.isVisible)
        exit(48);
    self.selectionModes |= allowHover ? 1 : 2;
    return NSZeroRect; // Cancel without capturing the user's display.
}
- (void)testCaptureVisibility {
    [self capture:nil];
    if (self.client.isVisible)
        exit(49);
    [self showClient:nil];
    if (!self.client.isVisible)
        exit(50);
    [self toggleRecord:nil];
    if (self.client.isVisible || self.selectionModes != 3)
        exit(51);
    self.recSession = [AVCaptureSession new];
    [self showClient:nil];
    if (self.client.isVisible)
        exit(52);
    self.recSession = nil;
    NSLog(@"Client stays hidden during annotation, recording and cancellation");
}
- (NSDictionary *)bridge:(NSDictionary *)info {
    if ([info[@"client"] isEqual:@"catalog"])
        return @{
            @"active" : @"codex",
            @"session" : @"abc00112",
            @"token_savings" : @{
                @"vision_mode" : @"balanced",
                @"tokens_saved_total" : @18420,
                @"tokens_saved_formatted" : @"18.4K",
                @"vision_saved" : @11200,
                @"locator_saved" : @7220,
                @"keyframe_saved" : @0,
            },
            @"agents" : @[
                @{@"id" : @"t3", @"name" : @"T3 Code", @"mode" : @"原对话"},
                @{@"id" : @"codex", @"name" : @"Codex", @"mode" : @"入队或续接"},
                @{@"id" : @"claude", @"name" : @"Claude Code", @"mode" : @"终端续接"},
                @{@"id" : @"agy", @"name" : @"Antigravity", @"mode" : @"终端续接"},
                @{@"id" : @"pi", @"name" : @"Pi", @"mode" : @"终端续接"},
                @{@"id" : @"manual", @"name" : @"手动复制", @"mode" : @"Zed、Gemini"}
            ]
        };
    if ([info[@"client"] isEqual:@"history"])
        return @{
            @"items" : @[
                @{
                    @"id" : @"rev123",
                    @"name" : @"Desktop · Brave Browser",
                    @"kind" : @"desktop",
                    @"status" : @"submitted",
                    @"delivery" : @"sent",
                    @"completed" : @NO,
                    @"agent" : @"Codex",
                    @"count" : @2,
                    @"created" : @([[NSDate date] timeIntervalSince1970] - 120),
                    @"preview" : @"把按钮改成浅蓝色并缩小间距",
                    @"message" : @"[AgentReview Desktop] rev123",
                    @"markdown" : @"# AgentReview 桌面批注\n- 把按钮改成浅蓝色并缩小间距"
                },
                @{
                    @"id" : @"rev456",
                    @"name" : @"Desktop · Keynote",
                    @"kind" : @"desktop",
                    @"status" : @"review",
                    @"delivery" : @"sent",
                    @"completed" : @YES,
                    @"can_verify" : @YES,
                    @"screen_rect" : @[ @120, @140, @560, @320 ],
                    @"agent" : @"T3",
                    @"count" : @1,
                    @"created" : @([[NSDate date] timeIntervalSince1970] - 3600),
                    @"preview" : @"第 3 页图表标题字号放大",
                    @"message" : @"[AgentReview Desktop] rev456",
                    @"markdown" : @"# AgentReview 桌面批注\n- 第 3 页图表标题字号放大"
                }
            ]
        };
    if ([info[@"client"] isEqual:@"sessions"])
        return @{
            @"sessions" : @[
                @{
                    @"id" : @"live-tty:/dev/ttys003",
                    @"title" : @"agentreview · 终端对话",
                    @"project" : @"/Projects/agentreview",
                    @"host" : @"Ghostty",
                    @"live_tty" : @"/dev/ttys003",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970])
                },
                @{
                    @"id" : @"abc00112",
                    @"title" : @"优化工作台的数据面板",
                    @"project" : @"/Projects/atlas",
                    @"branch" : @"main",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970] - 180)
                },
                @{
                    @"id" : @"fce23809",
                    @"title" : @"AgentReview 客户端设计",
                    @"project" : @"/Projects/agentreview",
                    @"branch" : @"feat/native-ui",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970] - 2400)
                },
                @{
                    @"id" : @"c9f56d81",
                    @"title" : @"Refine onboarding and keyboard shortcuts",
                    @"project" : @"/Projects/studio",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970] - 7200)
                }
            ]
        };
    if ([info[@"agent"] isEqual:@"t3"] && [info[@"session"] isEqual:@"hosted"])
        return @{@"target" : @"hosted", @"label" : @"T3 · hosted"};
    if ([info[@"client"] isEqual:@"bind"] && [info[@"session"] isEqual:@"fce23809"])
        return @{@"target" : @"test", @"label" : @"Codex · e23809"};
    exit(41);
}
@end
static void snapshot(NSView *v, NSString *name) {
    if (!getenv("AR_TEST_SHOTS"))
        return;
    [v displayIfNeeded];
    NSBitmapImageRep *rep = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
    [v cacheDisplayInRect:v.bounds toBitmapImageRep:rep];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
        writeToFile:[NSString stringWithFormat:@"%s/%@.png", getenv("AR_TEST_SHOTS"), name]
         atomically:YES];
}
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        if (getenv("AR_TEST_DARK"))
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        else
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
        DemoClient *desk = [DemoClient new];
        desk.label = @"Codex · c00112";
        dispatch_async(dispatch_get_main_queue(), ^{
          [desk showClient:nil];
          dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            if (desk.sessions.count != 4)
                exit(42);
            ARRow *r = desk.conversations.documentView.subviews[2];
            [r performClick:nil];
            if (!desk.connect.enabled)
                exit(43);
            snapshot(desk.client.contentView, @"sessions");
            desk.search.stringValue = @"客户端设计";
            [desk controlTextDidChange:[NSNotification
                                           notificationWithName:NSControlTextDidChangeNotification
                                                         object:desk.search]];
            if (desk.connect.enabled || desk.conversations.documentView.subviews.count != 1)
                exit(44);
            [desk.conversations.documentView.subviews.firstObject performClick:nil];
            [desk.connect performClick:nil];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
              if (![desk.target isEqual:@"test"])
                  exit(45);
              [desk general:nil];
              snapshot(desk.client.contentView, @"general");
              if (getenv("AR_TEST_SHOTS")) {
                  for (NSView *sub in desk.detail.subviews) {
                      if ([sub isKindOfClass:NSScrollView.class]) {
                          NSScrollView *sv = (NSScrollView *)sub;
                          [sv.contentView scrollToPoint:NSMakePoint(0, 410)];
                          [sv reflectScrolledClipView:sv.contentView];
                          break;
                      }
                  }
                  snapshot(desk.client.contentView, @"general_token");
              }
              [desk showHistory:nil];
              dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 2),
                             dispatch_get_main_queue(), ^{
                               if (desk.historyItems.count != 2)
                                   exit(53);
                               snapshot(desk.client.contentView, @"history");
                               if (getenv("AR_TEST_SHOTS")) {
                                   desk.selectedHistoryIndex = 1;
                                   [desk drawHistory];
                                   snapshot(desk.client.contentView, @"history_detail");
                                   desk.selectedHistoryIndex = -1;
                                   [desk drawHistory];
                               }
                               // Verify live history search filtering
                               desk.historySearch.stringValue = @"Keynote";
                               [desk controlTextDidChange:
                                         [NSNotification
                                             notificationWithName:NSControlTextDidChangeNotification
                                                           object:desk.historySearch]];
                               if (desk.historyScroll.documentView.subviews.count != 1)
                                   exit(56);
                               desk.historySearch.stringValue = @"";
                               [desk controlTextDidChange:
                                         [NSNotification
                                             notificationWithName:NSControlTextDidChangeNotification
                                                           object:desk.historySearch]];
                               // Verify ARMarkupCanvas compositing (arrow, rect, pin, pen, mosaic redact) & undo
                               ARMarkupCanvas *cv = [[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0, 0, 200, 120)];
                               cv.image = [NSImage imageWithSize:NSMakeSize(200, 120)
                                                         flipped:NO
                                                  drawingHandler:^BOOL(NSRect r) {
                                                    [NSColor.whiteColor setFill];
                                                    NSRectFill(r);
                                                    return YES;
                                                  }];
                               ARMarkupShape *sh = [ARMarkupShape new];
                               sh.tool = ARMarkupToolArrow;
                               sh.startNorm = NSMakePoint(0.2, 0.2);
                               sh.endNorm = NSMakePoint(0.8, 0.8);
                               [cv.shapes addObject:sh];
                               ARMarkupShape *pin = [ARMarkupShape new];
                               pin.tool = ARMarkupToolPin;
                               pin.startNorm = NSMakePoint(0.35, 0.65);
                               pin.stepNumber = 1;
                               [cv.shapes addObject:pin];
                               ARMarkupShape *red = [ARMarkupShape new];
                               red.tool = ARMarkupToolRedact;
                               red.startNorm = NSMakePoint(0.55, 0.15);
                               red.endNorm = NSMakePoint(0.90, 0.35);
                               [cv.shapes addObject:red];
                               if (!pngFor([cv renderedImage]).length)
                                   exit(54);
                               NSImage *renderedSample = [cv renderedImage];
                               [cv undoLast];
                               if (cv.shapes.count != 2)
                                   exit(55);
                               // Capture Queue Manager visual snapshot when AR_TEST_SHOTS is set
                               if (getenv("AR_TEST_SHOTS")) {
                                   NSString *b64 =
                                       [pngFor(renderedSample) base64EncodedStringWithOptions:0];
                                   [desk.queue addObject:[@{
                                       @"text" : @"把导航栏按钮圆角改成 8px，并加大左右内边距",
                                       @"application" : @"Brave Browser",
                                       @"element_label" : @"按钮 #submit-btn",
                                       @"png" : b64
                                   } mutableCopy]];
                                   [desk.queue addObject:[@{
                                       @"text" : @"这里卡片标题和副标题行距太紧，建议调宽 4px",
                                       @"application" : @"Brave Browser",
                                       @"url" : @"http://localhost:3000/dashboard",
                                       @"png" : b64
                                   } mutableCopy]];
                                   [desk manageQueue:nil];
                                   snapshot(desk.queueWindow.contentView, @"queue");
                                   [desk.queueWindow orderOut:nil];
                                   [desk.queue removeAllObjects];
                                   [desk saveQueueToDisk];

                                   // Exercise ARCompareView + capture Before/After Visual Verification modal snapshot
                                   NSString *shotDir = [NSString stringWithUTF8String:getenv("AR_TEST_SHOTS")];
                                   NSString *bPath = [shotDir stringByAppendingPathComponent:@"_tmp_before.png"];
                                   NSString *aPath = [shotDir stringByAppendingPathComponent:@"_tmp_after.png"];
                                   NSString *dPath = [shotDir stringByAppendingPathComponent:@"_tmp_diff.png"];
                                   NSImage *bImg = [NSImage imageWithSize:NSMakeSize(560, 300)
                                                                  flipped:NO
                                                           drawingHandler:^BOOL(NSRect r) {
                                                             [[NSColor colorWithRed:0.95 green:0.96 blue:0.98 alpha:1] setFill];
                                                             NSRectFill(r);
                                                             [[NSColor colorWithRed:0.86 green:0.88 blue:0.92 alpha:1] setFill];
                                                             [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(160, 118, 240, 56) xRadius:4 yRadius:4] fill];
                                                             [@"Upgrade to Pro" drawAtPoint:NSMakePoint(222, 138)
                                                                             withAttributes:@{NSFontAttributeName : [NSFont systemFontOfSize:15 weight:NSFontWeightMedium], NSForegroundColorAttributeName : NSColor.darkGrayColor}];
                                                             return YES;
                                                           }];
                                   NSImage *aImg = [NSImage imageWithSize:NSMakeSize(560, 300)
                                                                  flipped:NO
                                                           drawingHandler:^BOOL(NSRect r) {
                                                             [[NSColor colorWithRed:0.95 green:0.96 blue:0.98 alpha:1] setFill];
                                                             NSRectFill(r);
                                                             [[NSColor colorWithRed:0.145 green:0.388 blue:0.922 alpha:1] setFill];
                                                             [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(160, 118, 240, 56) xRadius:14 yRadius:14] fill];
                                                             [@"Upgrade to Pro" drawAtPoint:NSMakePoint(222, 138)
                                                                             withAttributes:@{NSFontAttributeName : [NSFont systemFontOfSize:15 weight:NSFontWeightSemibold], NSForegroundColorAttributeName : NSColor.whiteColor}];
                                                             return YES;
                                                           }];
                                   [pngFor(bImg) writeToFile:bPath atomically:YES];
                                   [pngFor(aImg) writeToFile:aPath atomically:YES];
                                   [pngFor(aImg) writeToFile:dPath atomically:YES];
                                   [desk showVerifyModalForReport:@{
                                       @"id" : @"rev456",
                                       @"verdict" : @"changed",
                                       @"summary" : @"选区内变更 14.2% · 结构保持 94.8%",
                                       @"before_path" : bPath,
                                       @"after_path" : aPath,
                                       @"diff_path" : dPath,
                                       @"screen_rect" : @[ @120, @140, @560, @320 ],
                                   }];
                                   if ([desk.verifyCompareView mouseDownCanMoveWindow])
                                       exit(57);
                                   snapshot(desk.verifyPanel.contentView, @"verify");
                                   [desk.verifyPanel orderOut:nil];
                                   [NSFileManager.defaultManager removeItemAtPath:bPath error:nil];
                                   [NSFileManager.defaultManager removeItemAtPath:aPath error:nil];
                                   [NSFileManager.defaultManager removeItemAtPath:dPath error:nil];
                               }
                               [desk displayAgent:desk.agentRows[3]];
                               desk.loadID++;
                               desk.sessions = @[ @{
                                   @"id" : @"hosted",
                                   @"source" : @"t3",
                                   @"provider" : @"antigravity_2",
                                   @"title" : @"Example",
                                   @"project" : @"/tmp",
                                   @"settled" : @YES
                               } ];
                               [desk drawSessions];
                               [desk.conversations.documentView.subviews.firstObject performClick:nil];
                               [desk.connect performClick:nil];
                               dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC),
                                              dispatch_get_main_queue(), ^{
                                                if (![desk.target isEqual:@"hosted"] ||
                                                    ![desk.activeAgent isEqual:@"t3"])
                                                    exit(46);
                                                [desk testCaptureVisibility];
                                                [desk.client close];
                                                NSLog(@"Native client search, history, markup, binding and settings OK");
                                                exit(0);
                                              });
                             });
            });
          });
        });
        [NSApp run];
    }
    return 1;
}
