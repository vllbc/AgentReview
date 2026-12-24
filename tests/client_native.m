// Isolated settings flow using the native window and synthetic session metadata.
#define main desktopMain
#import "../agentreview/Desktop.m"
#undef main

@interface DemoClient : Desk
@property NSUInteger selectionModes;
@property(atomic,copy) NSArray *disconnected;
@property(copy) NSString *receiverToast;
@property BOOL testingStandalone;
@property(copy) NSString *reopenedID;
@property(strong) NSNumber *reopenedVersion;
@end
@implementation DemoClient
- (void)openReviewFile:(NSString *)rid version:(NSNumber *)version {
    self.reopenedID=rid;
    self.reopenedVersion=version;
}
- (BOOL)isStandalone { return self.testingStandalone; }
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
    [self captureFrozenNow:nil];
    if (self.client.isVisible)
        exit(49);
    [self showClient:nil];
    if (!self.client.isVisible)
        exit(50);
    [self toggleRecord:nil];
    if (self.client.isVisible || !self.recPrepActive)
        exit(51);
    [self cancelRecordingPrep:nil];
    if (self.client.isVisible || self.recPrepActive)
        exit(58);
    [self showClient:nil];
    [self toggleRecordDirect:nil];
    if (self.client.isVisible || self.selectionModes != 3)
        exit(59);
    self.recSession = [AVCaptureSession new];
    [self showClient:nil];
    if (self.client.isVisible)
        exit(52);
    self.recSession = nil;
    NSLog(@"Client stays hidden during annotation, recording and cancellation");
}
- (void)showFloatingHudToast:(NSString *)value {
    self.receiverToast=value;
}
- (void)waitForReceiver {
    NSDate *deadline=[NSDate dateWithTimeIntervalSinceNow:2];
    while (self.binding && deadline.timeIntervalSinceNow>0)
        [NSRunLoop.mainRunLoop runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:.02]];
    if (self.binding) exit(88);
}
- (void)testQuickSwitch {
    NSMutableDictionary *note=[@{@"target":@"hosted",@"text":@"pending",@"ocr_text":@"from source",
        @"source_project":@"/private/synthetic",@"url":@"https://old.local",@"approved_context":@{},
        @"evidence_reviewed":@YES} mutableCopy];
    self.composeActiveInfo=note;
    self.lastSentMarkdown=@"old contents";
    [self applyQuickReceiverDict:@{@"target":@"gone"}];
    if (!self.binding || ![self.target isEqual:@"hosted"]) exit(89);
    [self applyQuickReceiverDict:@{@"target":@"unrelated"}];
    [self dispatchItems:@[note]];
    if (self.sending || note[@"request_id"]) exit(90);
    [self waitForReceiver];
    if (![self.target isEqual:@"hosted"] || ![note[@"target"] isEqual:@"hosted"] ||
        ![self.receiverToast containsString:@"closed"] || !self.lastSentMarkdown.length) exit(91);
    [self applyQuickReceiverDict:@{@"target":@"destination"}];
    if (![self.target isEqual:@"hosted"]) exit(92);
    [self waitForReceiver];
    if (![self.target isEqual:@"destination"] || ![note[@"target"] isEqual:@"destination"] ||
        ![note[@"minimal"] boolValue] || note[@"approved_context"] || note[@"source_project"] ||
        note[@"ocr_text"] || note[@"url"] || self.lastSentMarkdown) exit(93);
    self.composeActiveInfo=nil;
    NSLog(@"Pending, failed and successful quick selection OK");
}
- (NSDictionary *)bridge:(NSDictionary *)info {
    if ([info[@"client"] isEqual:@"browser_sessions"]) {
        NSNumber *expires=@(NSDate.date.timeIntervalSince1970+3600);
        return @{@"sessions":@[
            @{@"id":@"abcd1123456789ab",@"browser":@"Chrome",@"scope":@"*",@"expires":expires},
            @{@"id":@"98ef001234567890",@"browser":@"Safari",@"scope":@"b9a61d2144275669",@"expires":expires}]};
    }
    if ([info[@"client"] isEqual:@"revoke_browser"]) {
        self.disconnected=info[@"ids"];
        return @{@"revoked":@(self.disconnected.count)};
    }
    if ([info[@"client"] isEqual:@"bind_recent"]) {
        if ([info[@"target"] isEqual:@"gone"]) return @{@"error":@"closed"};
        if ([info[@"target"] isEqual:@"destination"])
            return @{@"target":@"destination",@"label":@"T3 · nation",@"agent":@"t3",@"session":@"destination"};
        exit(94);
    }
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
                @{@"id" : @"codex", @"name" : @"Codex", @"mode" : @"原终端直投 / 桌面队列"},
                @{@"id" : @"claude", @"name" : @"Claude Code", @"mode" : @"原终端直投 / 续接"},
                @{@"id" : @"opencode", @"name" : @"OpenCode", @"mode" : @"原终端直投 / GUI 接口"},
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
                    @"batch" : @"batch123",
                    @"project":@"/tmp/Example", @"retention":@{@"state":@"active"},
                    @"lease" : @{@"worker":@"Codex", @"expires":@(NSDate.date.timeIntervalSince1970+720)},
                    @"tracked": @YES,
                    @"entries":@[
                        @{@"type":@"comment",@"text":@"把按钮改成浅蓝色并缩小间距",@"progress":@"question",@"reply":@"浅蓝色使用哪种色值？",@"comment_id":@"c1"},
                        @{@"type":@"comment",@"text":@"统一按钮高度",@"progress":@"ready",@"comment_id":@"c2"}
                    ],
                    @"activity":@[
                        @{@"action":@"claimed",@"at":@(NSDate.date.timeIntervalSince1970-73),@"actor":@"Codex"},
                        @{@"action":@"question",@"comment_id":@"c1",@"message":@"浅蓝色使用哪种色值？",@"at":@(NSDate.date.timeIntervalSince1970-20),@"actor":@"Codex"}
                    ],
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
                    @"surface" : @"tui_live",
                    @"surface_label" : @"Ghostty",
                    @"delivery_mode" : @"tty_inject",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970])
                },
                @{
                    @"id" : @"abc00112",
                    @"title" : @"优化工作台的数据面板",
                    @"project" : @"/Projects/atlas",
                    @"branch" : @"main",
                    @"surface" : @"gui_desktop",
                    @"surface_label" : @"Codex Desktop",
                    @"delivery_mode" : @"queue_or_resume",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970] - 180)
                },
                @{
                    @"id" : @"fce23809",
                    @"title" : @"AgentReview 客户端设计",
                    @"project" : @"/Projects/agentreview",
                    @"branch" : @"feat/native-ui",
                    @"surface" : @"gui_ide",
                    @"surface_label" : @"VS Code",
                    @"delivery_mode" : @"queue_or_resume",
                    @"updated_at" : @([[NSDate date] timeIntervalSince1970] - 2400)
                },
                @{
                    @"id" : @"c9f56d81",
                    @"title" : @"Refine onboarding and keyboard shortcuts",
                    @"project" : @"/Projects/studio",
                    @"surface" : @"tui_history",
                    @"surface_label" : @"CLI 历史",
                    @"delivery_mode" : @"terminal_resume",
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
static NSView *identified(NSView *root, NSString *identifier) {
    if ([root.identifier isEqual:identifier]) return root;
    for (NSView *child in root.subviews) {
        NSView *found=identified(child,identifier);
        if (found) return found;
    }
    return nil;
}

static void testPermissionReturn(DemoClient *desk) {
    desk.testScreenPermOverride=-1;
    desk.testingStandalone=YES;
    [desk general:nil];
    if (identified(desk.detail,@"setupSigning") || !identified(desk.detail,@"standaloneSigning")) exit(107);
    if (![desk preparePermission]) exit(108);
    [desk setValue:@"ScreenCapture" forKey:@"pendingPermission"];
    [desk applicationDidBecomeActive:[NSNotification notificationWithName:NSApplicationDidBecomeActiveNotification object:NSApp]];
    if (!identified(desk.detail,@"permissionRecovery") || !identified(desk.detail,@"permissionRestart") ||
        !identified(desk.detail,@"permissionClipboard")) exit(109);
    snapshot(desk.client.contentView,@"permission_recovery");
    desk.testScreenPermOverride=1;
    [(NSButton *)identified(desk.detail,@"permissionRecheck") performClick:nil];
    if (!desk.lastScreenGrant || identified(desk.detail,@"permissionRecovery") ||
        [desk valueForKey:@"pendingPermission"]) exit(110);
    desk.testScreenPermOverride=0;
    desk.testingStandalone=NO;
    [desk general:nil];
    if (!identified(desk.detail,@"setupSigning")) exit(111);
    NSLog(@"Permission retry, grant and bundled signing state OK");
}

static void testDeliveryRecovery(DemoClient *desk) {
    NSArray *original=desk.historyItems;
    NSMutableDictionary *row=[original.firstObject mutableCopy];
    [row removeObjectsForKeys:@[@"lease",@"tracked",@"activity"]];
    row[@"revision"]=@"original";
    row[@"receiver_label"]=@"Codex · 543210";
    row[@"entries"]=@[@{@"type":@"comment",@"text":@"把按钮改成浅蓝色并缩小间距"}];
    desk.selectedHistoryIndex=0;
    for (NSString *status in @[@"uncertain",@"blocked",@"received"]) {
        row[@"delivery"]=status;
        row[@"delivery_error"]=[status isEqual:@"received"] ? @"" : @"原接收会话已断开，请检查连接";
        desk.historyItems=@[[row copy]];
        [desk drawHistory];
        NSButton *retry=(id)identified(desk.detail, @"retryOriginal");
        if ([status isEqual:@"received"]) {
            if (retry || !identified(desk.detail, @"receiptConfirmed")) exit(114);
        } else if (!retry.enabled || retry.tag!=0) exit(113);
        snapshot(desk.client.contentView,[@"delivery_" stringByAppendingString:status]);
    }
    row[@"kind"]=@"document";
    row[@"version"]=@4;
    row[@"delivery"]=@"blocked";
    row[@"attachment_missing"]=@YES;
    desk.historyItems=@[[row copy]];
    [desk drawHistory];
    NSButton *openFile=(id)identified(desk.detail,@"openMissingSource");
    if (identified(desk.detail,@"retryOriginal") || !openFile) exit(184);
    [openFile performClick:nil];
    if (![desk.reopenedID isEqual:row[@"id"]] || ![desk.reopenedVersion isEqual:@4]) exit(185);
    snapshot(desk.client.contentView,@"delivery_missing");
    desk.historyItems=original;
    desk.selectedHistoryIndex=-1;
    [desk drawHistory];
}

static NSPopUpButton *browserChoices(NSView *root) {
    if ([root.identifier isEqual:@"pairedBrowsers"]) return (NSPopUpButton *)root;
    for (NSView *child in root.subviews) {
        NSPopUpButton *picker=browserChoices(child);
        if (picker) return picker;
    }
    return nil;
}
static void testBrowserPicker(DemoClient *desk) {
    for (NSNumber *code in @[@(NSAlertFirstButtonReturn),@(NSAlertSecondButtonReturn),@(NSAlertThirdButtonReturn)]) {
        desk.disconnected=nil;
        NSTimer *prompt=[NSTimer timerWithTimeInterval:0.1 repeats:NO block:^(NSTimer *timer) {
            NSPopUpButton *browser=browserChoices(NSApp.modalWindow.contentView);
            if (browser.numberOfItems!=2 || ![browser.selectedItem.title containsString:@"Chrome"]) exit(95);
            [browser selectItemAtIndex:1];
            if (![browser.selectedItem.title containsString:@"b9a61d21"]) exit(96);
            if (code.integerValue==NSAlertSecondButtonReturn) snapshot(NSApp.modalWindow.contentView,@"connections");
            [NSApp stopModalWithCode:code.integerValue];
        }];
        [NSRunLoop.mainRunLoop addTimer:prompt forMode:NSModalPanelRunLoopMode];
        [desk showPairedBrowsers:[desk bridge:@{@"client":@"browser_sessions"}][@"sessions"]];
        NSDate *limit=[NSDate dateWithTimeIntervalSinceNow:.45];
        while (code.integerValue!=NSAlertFirstButtonReturn && !desk.disconnected && limit.timeIntervalSinceNow>0)
            [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.01]];
        if (code.integerValue==NSAlertFirstButtonReturn && desk.disconnected) exit(97);
        if (code.integerValue==NSAlertSecondButtonReturn && ![desk.disconnected isEqual:@[@"98ef001234567890"]]) exit(98);
        if (code.integerValue==NSAlertThirdButtonReturn && ![desk.disconnected isEqual:@[@"abcd1123456789ab",@"98ef001234567890"]]) exit(99);
    }
}
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSUserDefaults.standardUserDefaults setVolatileDomain:@{ARLanguageKey:getenv("AR_TEST_EN") ? @"en" : @"zh",
            ARHotkeyAnnotateKey:@{@"keyCode":@(kVK_ANSI_B),@"mods":@(controlKey|shiftKey)}}
                                                      forName:NSArgumentDomain];
        if (getenv("AR_TEST_DARK"))
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        else
            NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];
        DemoClient *desk = [DemoClient new];
        if (![arPermissionResetArguments(YES) isEqual:@[@"reset", @"Accessibility", @"local.agentreview.desktop"]] ||
            ![arPermissionResetArguments(NO) isEqual:@[@"reset", @"ScreenCapture", @"local.agentreview.desktop"]])
            exit(80);
        desk.signingStable = YES;
        if (![desk preparePermission]) exit(81);
        desk.signingStable = NO;
        desk.label = @"Codex · c00112";
        dispatch_async(dispatch_get_main_queue(), ^{
          [desk showClient:nil];
          dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            if (desk.sessions.count != 4)
                exit(42);
            desk.firstRunHint=YES;
            [desk layoutDetailForSessions];
            BOOL foundWelcome=NO;
            for (NSView *view in desk.detail.subviews)
                if ([view.identifier isEqual:@"gettingStarted"]) foundWelcome=YES;
            if (!foundWelcome) exit(82);
            NSTextField *steps=(NSTextField *)identified(desk.detail,@"firstRunSteps");
            if (![steps.stringValue containsString:@"⌃⇧B"] || ![steps.stringValue containsString:@"⌘↩"] ||
                ![steps.stringValue containsString:L(@"发送",@"send")]) exit(181);
            snapshot(desk.client.contentView,@"welcome");
            setenv("AR_MANUAL_ONLY","1",1);
            [desk layoutDetailForSessions];
            steps=(NSTextField *)identified(desk.detail,@"firstRunSteps");
            if (![steps.stringValue containsString:L(@"复制",@"copy")] || !desk.connect.hidden) exit(182);
            unsetenv("AR_MANUAL_ONLY");
            desk.firstRunHint=NO;
            [desk layoutDetailForSessions];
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
              testPermissionReturn(desk);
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
                  [desk general:nil];
                  for (NSView *view in desk.detail.subviews) {
                      if ([view.identifier isEqual:@"settingsScroll"]) {
                          NSScrollView *scroll=(NSScrollView *)view;
                          if (NSMinY(scroll.contentView.bounds)<390) exit(83);
                          [scroll.contentView scrollToPoint:NSMakePoint(0,770)];
                          [scroll reflectScrolledClipView:scroll.contentView];
                      }
                  }
                  snapshot(desk.client.contentView, @"storage");
                  testBrowserPicker(desk);
              }
              [desk showHistory:nil];
              dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 2),
                             dispatch_get_main_queue(), ^{
                               if (desk.historyItems.count != 2)
                                   exit(53);
                               snapshot(desk.client.contentView, @"history");
                               testDeliveryRecovery(desk);
                               if (getenv("AR_TEST_SHOTS")) {
                                   desk.selectedHistoryIndex = 0;
                                   [desk drawHistory];
                                   snapshot(desk.client.contentView, @"history_work");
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
                               desk.activeCanvas = cv;
                               NSMutableDictionary *evidence = [NSMutableDictionary dictionary];
                               [desk prepareEvidence:evidence];
                               if (![desk prepareBaseline:evidence mode:nil] || !evidence[@"masks"] || evidence[@"raw_png"]) exit(72);
                               NSData *cleanPNG = [[NSData alloc] initWithBase64EncodedString:evidence[@"safe_baseline_png"] options:0];
                               NSBitmapImageRep *clean = [NSBitmapImageRep imageRepWithData:cleanPNG];
                               if (!clean || [cleanPNG isEqual:pngFor(renderedSample)] ||
                                   [clean colorAtX:clean.pixelsWide*0.7 y:clean.pixelsHigh*0.75].redComponent > 0.3 ||
                                   [clean colorAtX:clean.pixelsWide*0.35 y:clean.pixelsHigh*0.35].greenComponent < 0.95) exit(73);
                               desk.activeCanvas = nil;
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
                                       @"verdict" : @"changed", @"report_id":@"r2", @"comment_id":@"c1",
                                       @"ignore_regions":@[], @"note":@"将升级按钮改成蓝底白字，圆角改为 14px，保持按钮宽度不变。",
                                       @"summary" : @"选区内变更 14.2% · 结构保持 94.8%",
                                       @"changed_pct" : @14.2,
                                       @"ssim" : @0.948,
                                       @"before_path" : bPath,
                                       @"after_path" : aPath,
                                       @"diff_path" : dPath,
                                       @"screen_rect" : @[ @120, @140, @560, @320 ],
                                   }];
                                   if ([desk.verifyCompareView mouseDownCanMoveWindow])
                                       exit(57);
                                   snapshot(desk.verifyPanel.contentView, @"verify");
                                   if (![desk.verifyCompareView accessibilityPerformIncrement] || desk.verifyCompareView.splitPos<=0.5) exit(74);
                                   if (![desk.verifyCompareView accessibilityPerformDecrement]) exit(75);
                                   NSArray *batchRows=@[
                                       @{@"comment_id":@"a",@"note":@"放大实验对比图，保留图例和单位。",@"page":@3,@"auto_report":@{@"page":@3,@"after_page":@4}},
                                       @{@"comment_id":@"b",@"note":@"这一段先保留，等第二轮实验完成再复核。",@"page":@6,@"needs_review":@YES,@"auto_report":@{@"page":@6,@"after_page":@7}},
                                       @{@"comment_id":@"c",@"note":@"补充附录里的参数来源。",@"page":@8}];
                                   NSTimer *batchTimer=[NSTimer timerWithTimeInterval:.15 repeats:NO block:^(NSTimer *timer) {
                                       if (desk.batchChecks.count!=3 || !desk.batchApprove.enabled) exit(101);
                                       if (desk.batchChecks[1].state!=NSControlStateValueOff || desk.batchAll.state!=NSControlStateValueMixed) exit(105);
                                       desk.batchAll.state=NSControlStateValueOff;
                                       [desk toggleBatchCheck:desk.batchAll];
                                       if (desk.batchApprove.enabled) exit(102);
                                       [desk.batchAll performClick:nil];
                                       [desk.batchChecks[1] performClick:nil];
                                       if (desk.batchAll.state!=NSControlStateValueMixed || !desk.batchApprove.enabled) exit(103);
                                       snapshot(NSApp.modalWindow.contentView,@"batch_verify");
                                       [NSApp stopModalWithCode:NSAlertFirstButtonReturn];
                                   }];
                                   [NSRunLoop.mainRunLoop addTimer:batchTimer forMode:NSModalPanelRunLoopMode];
                                   [desk showBatchReview:@{@"id":@"test",@"name":@"论文初稿.pdf",@"items":batchRows}];
                                   if (![desk.batchUnchecked containsObject:@"b"]) exit(104);
                                   NSTimer *editorTimer=[NSTimer timerWithTimeInterval:.14 repeats:NO block:^(NSTimer *timer) {
                                       NSWindow *modal=NSApp.modalWindow;
                                       ARRegions *regions=(ARRegions *)modal.initialFirstResponder;
                                       if (![regions isKindOfClass:ARRegions.class] || !regions.diffMode) exit(76);
                                       for (NSNumber *key in @[@(kVK_Space),@(kVK_RightArrow),@(kVK_UpArrow),@(kVK_Space)]) {
                                           NSEvent *press=[NSEvent keyEventWithType:NSEventTypeKeyDown location:NSZeroPoint modifierFlags:NSEventModifierFlagShift
                                               timestamp:0 windowNumber:modal.windowNumber context:nil characters:@" " charactersIgnoringModifiers:@" " isARepeat:NO keyCode:key.unsignedShortValue];
                                           [regions keyDown:press];
                                       }
                                       if (regions.regions.count!=1) exit(77);
                                       [regions undoRegion:nil];
                                       [regions.regions addObject:@[@.73,@.05,@.96,@.17]];
                                       [regions invalidateRegions];
                                       snapshot(modal.contentView,@"ignore");
                                       [NSApp stopModalWithCode:NSAlertSecondButtonReturn];
                                   }];
                                   [NSRunLoop.mainRunLoop addTimer:editorTimer forMode:NSModalPanelRunLoopMode];
                                   [desk ignoreVerificationRegions:nil];
                                   NSMutableDictionary *pageReport=[desk.verifyReport mutableCopy];
                                   pageReport[@"comparison_scope"]=@"page";
                                   pageReport[@"page"]=@3;
                                   pageReport[@"after_page"]=@4;
                                   pageReport[@"page_count"]=@9;
                                   pageReport[@"before_count"]=@8;
                                   pageReport[@"page_match"]=@"content";
                                   pageReport[@"annotation_path"]=bPath;
                                   [desk showVerifyModalForReport:pageReport];
                                   if (desk.verifyPages.count!=2) exit(79);
                                   snapshot(desk.verifyPanel.contentView,@"verify_pages");
                                   NSButton *zoom=[NSButton new]; zoom.tag=1;
                                   [desk zoomDocumentProof:zoom];
                                   if (desk.verifyPages.lastObject.magnification<=1) exit(80);
                                   zoom.tag=0; [desk zoomDocumentProof:zoom];
                                   if (desk.verifyPages.firstObject.magnification!=1) exit(81);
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
                                                [desk testQuickSwitch];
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
