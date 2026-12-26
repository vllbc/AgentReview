- (void)clearVerifyBatch {
    self.verifyBatchItems = nil;
    self.verifyBatchReviewId = nil;
    self.verifyBatchIndex = 0;
}
- (void)syncPendingAfterDecision:(id)pending forReview:(NSString *)rid {
    if (!rid.length) return;
    if ([pending isKindOfClass:NSDictionary.class]) {
        self.pendingVerifyInfo = pending;
        self.verifyUnavailable = NO;
        self.lastNotifiedVerifyId = nil;
    } else if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        self.verifyUnavailable = NO;
    }
    [self layoutFloatingDock];
    [self syncFloatingDock];
}
- (void)advanceVerifyBatchWithItems:(NSArray *)items
                           reviewId:(NSString *)rid
                     preferredIndex:(NSInteger)preferredIndex
                              toast:(NSString *)toast {
    if (!items.count || !rid.length) {
        [self clearVerifyBatch];
        [self.verifyPanel orderOut:nil];
        return;
    }
    self.verifyBatchReviewId = rid;
    self.verifyBatchItems = [items mutableCopy];
    NSInteger nextIdx = MAX(0, MIN(preferredIndex, (NSInteger)items.count - 1));
    self.verifyBatchIndex = nextIdx;
    if (toast.length)
        [self flashDockToast:toast];
    [self inspectPendingItem:items[nextIdx]];
}
- (void)verifyPrevItem:(id)sender {
    if (self.verifying || self.verifyBatchItems.count <= 1 || self.verifyBatchIndex <= 0)
        return;
    self.verifyBatchIndex--;
    [self inspectPendingItem:self.verifyBatchItems[self.verifyBatchIndex]];
}
- (void)verifyNextItem:(id)sender {
    if (self.verifying || self.verifyBatchItems.count <= 1 ||
        self.verifyBatchIndex + 1 >= (NSInteger)self.verifyBatchItems.count)
        return;
    self.verifyBatchIndex++;
    [self inspectPendingItem:self.verifyBatchItems[self.verifyBatchIndex]];
}
- (void)verifyBackToList:(id)sender {
    if (self.verifying)
        return;
    NSString *rid = self.verifyBatchReviewId ?: self.verifyReport[@"id"] ?: @"";
    [self.verifyPanel orderOut:nil];
    if (rid.length)
        [self loadBatchReview:rid];
}
- (void)toggleBatchCheck:(NSButton *)sender {
    if (sender==self.batchAll)
        for (NSButton *box in self.batchChecks) {
            box.state=sender.state==NSControlStateValueOff ? NSControlStateValueOff : NSControlStateValueOn;
            [box setNeedsDisplay:YES];
        }
    NSInteger n=0;
    for (NSButton *box in self.batchChecks) if (box.state==NSControlStateValueOn) n++;
    self.batchAll.state=n==0 ? NSControlStateValueOff : (n==self.batchChecks.count ? NSControlStateValueOn : NSControlStateValueMixed);
    [self.batchAll setNeedsDisplay:YES];
    self.batchApprove.enabled=n>0;
    self.batchApprove.title=[NSString stringWithFormat:L(@"通过所选（%ld）",@"Approve Selected (%ld)"),(long)n];
    [self.batchApprove setNeedsDisplay:YES];
}
- (void)inspectBatchRow:(NSButton *)sender {
    [NSApp stopModalWithCode:2000+sender.tag];
}
- (void)showBatchReview:(NSDictionary *)list {
    NSArray *rows=list[@"items"];
    NSString *rid=list[@"id"];
    if (!rows.count || self.batchChecks) return;
    CGFloat W = 588.0;
    CGFloat rowH = 62.0, rowGap = 8.0;
    CGFloat listH = MIN(342.0, MAX(rowH + 8.0, rows.count * (rowH + rowGap)));
    CGFloat H = 114.0 + listH + 62.0;
    NSPanel *panel = [[NSPanel alloc]
        initWithContentRect:NSMakeRect(0, 0, W, H)
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView
                    backing:NSBackingStoreBuffered
                      defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.level = MAX(NSFloatingWindowLevel, NSApp.keyWindow.level + 1);
    panel.hasShadow = YES;

    ARSheet *root = [[ARSheet alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    panel.contentView = root;

    iconBadge(root, @"checklist.checked", arAccentBlue(), NSMakeRect(20, 20, 32, 32));
    NSString *titleTxt = [NSString stringWithFormat:L(@"验收 %lu 条批注", @"Review %lu comments"),
                                                    (unsigned long)rows.count];
    NSTextField *hdr = caption(root, titleTxt, NSMakeRect(62, 18, W - 180, 22), 16.0, YES);
    hdr.font = [NSFont systemFontOfSize:16.0 weight:NSFontWeightBold];
    NSString *docName = [list[@"name"] length] ? list[@"name"] : L(@"待验收批注", @"Pending review");
    CGFloat nameW = MIN(160.0, arMeasurePillWidth(docName, 64.0));
    pillBadge(root, docName, NSMakeRect(W - 20 - nameW, 20, nameW, 22),
              NSColor.secondaryLabelColor, arSubtleSurface());
    caption(root,
            L(@"点「查看」可逐条对比并连续通过，或勾选后一键批量通过。",
              @"Click Inspect to step through items sequentially, or select to bulk-approve."),
            NSMakeRect(62, 42, W - 82, 17), 12.0, NO);
    hairline(root, 0, 68, W);

    // Select-all bar
    ARCheckboxButton *allBox = [[ARCheckboxButton alloc] initWithFrame:NSMakeRect(22, 78, 120, 24)];
    allBox.title = L(@"全选", @"Select All");
    allBox.font = [NSFont systemFontOfSize:12.5 weight:NSFontWeightSemibold];
    allBox.allowsMixedState = YES;
    allBox.target = self;
    allBox.action = @selector(toggleBatchCheck:);
    [root addSubview:allBox];
    self.batchAll = allBox;

    NSTextField *checkNote = caption(
        root, L(@"需手动核对的条目默认不勾选", @"Manual-check items start unchecked"),
        NSMakeRect(148, 81, W - 168, 17), 11.5, NO);
    checkNote.alignment = NSTextAlignmentRight;
    checkNote.textColor = NSColor.tertiaryLabelColor;

    NSScrollView *scroll = scroller(root, NSMakeRect(20, 108, W - 40, listH));
    NSView *doc = scroll.documentView;
    CGFloat rowW = W - 40.0;

    NSString *key=[NSString stringWithFormat:@"%@/%@/%@",rid,list[@"version"],list[@"completed_at"]];
    if (![self.batchSelectionKey isEqual:key]) self.batchUnchecked=nil;
    self.batchSelectionKey=key;

    NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.745 green:0.345 blue:0.025 alpha:1.0],
                                      [NSColor colorWithRed:0.992 green:0.765 blue:0.220 alpha:1.0]);
    NSMutableArray *boxes=[NSMutableArray array];
    for (NSInteger i=0;i<(NSInteger)rows.count;i++) {
        NSDictionary *row=rows[i];
        CGFloat y = i * (rowH + rowGap);
        NSString *note=row[@"note"] ?: @"";
        NSDictionary *proof=row[@"auto_report"];
        BOOL check=[row[@"needs_review"] boolValue];
        NSString *label=@"";
        if ([row[@"recording"] boolValue]) label=L(@"录屏 · 请回放核对",@"Recording · Play to review");
        else if ([proof[@"after_page"] integerValue]>0) {
            NSString *mode=check ? L(@"候选页，请核对",@"Check suggested pages") :
                ([proof[@"page_match"] isEqual:@"manual"] ? L(@"已选页码",@"Selected pages") : L(@"按内容匹配",@"Matched by content"));
            label=[NSString stringWithFormat:L(@"第 %@ 页 → 第 %@ 页 · %@",@"Page %@ → %@ · %@"),
                proof[@"page"],proof[@"after_page"],mode];
        } else if (check) label=L(@"需手动核对",@"Check manually");
        else if ([row[@"page"] integerValue]>0) label=[NSString stringWithFormat:L(@"第 %@ 页",@"Page %@"),row[@"page"]];
        else label=L(@"屏幕选区",@"Screen selection");

        ARCardView *card = cardBox(doc, NSMakeRect(0, y, rowW, rowH));
        card.cornerRadius = 10.0;

        NSString *title=[NSString stringWithFormat:@"%ld. %@",(long)i+1,[note stringByReplacingOccurrencesOfString:@"\n" withString:@" "]];
        ARCheckboxButton *box = [[ARCheckboxButton alloc] initWithFrame:NSMakeRect(12, 9, rowW - 114, 22)];
        box.title = title;
        box.font = [NSFont systemFontOfSize:13.0 weight:NSFontWeightMedium];
        box.target = self;
        box.action = @selector(toggleBatchCheck:);
        box.toolTip = note;
        box.accessibilityLabel = [NSString stringWithFormat:@"%@ · %@", title, label];
        BOOL off = self.batchUnchecked ? [self.batchUnchecked containsObject:row[@"comment_id"]] : check;
        box.state = off ? NSControlStateValueOff : NSControlStateValueOn;
        [card addSubview:box];
        [boxes addObject:box];

        if (check) {
            CGFloat pw = MIN(rowW - 140, arMeasurePillWidth(label, 84.0));
            pillBadge(card, label, NSMakeRect(36, 35, pw, 19), aaAmber,
                      [NSColor.systemOrangeColor colorWithAlphaComponent:0.14]);
        } else {
            NSTextField *hint = caption(card, label, NSMakeRect(37, 36, rowW - 142, 16), 11.5, NO);
            hint.textColor = NSColor.secondaryLabelColor;
        }

        ARActionButton *view = actionBtn(card, L(@"查看", @"Inspect"),
                                         NSMakeRect(rowW - 92, 17, 80, 28), self,
                                         @selector(inspectBatchRow:), ARBtnSubtle, @"chevron.right");
        view.symbolTrailing = YES;
        view.symbolPointSize = 9.5;
        view.cornerRadius = 7.5;
        view.tag = i;
    }
    doc.frame = NSMakeRect(0, 0, rowW, MAX(listH, rows.count * (rowH + rowGap)));

    ARDynamicBox *foot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, H - 60, W, 60)];
    foot.flippedCoords = YES;
    foot.bgColor = arCardBg();
    [root addSubview:foot];
    hairline(foot, 0, 0, W);

    ARActionButton *cancelBtn = actionBtn(foot, L(@"取消", @"Cancel"),
                                          NSMakeRect(20, 15, 76, 30), self, @selector(finishEvidence:),
                                          ARBtnSecondary, nil);
    cancelBtn.tag = NSAlertFirstButtonReturn;
    cancelBtn.cornerRadius = 8.0;
    cancelBtn.keyEquivalent = @"\e";

    CGFloat appW = arUseEnglish() ? 208.0 : 168.0;
    ARActionButton *approveBtn = actionBtn(foot, L(@"通过所选", @"Approve Selected"),
                                           NSMakeRect(W - 20 - appW, 15, appW, 30), self, @selector(finishEvidence:),
                                           ARBtnPrimary, @"checkmark.circle.fill");
    approveBtn.tag = NSAlertSecondButtonReturn;
    approveBtn.cornerRadius = 8.5;
    approveBtn.keyEquivalent = @"\r";
    approveBtn.keyEquivalentModifierMask = NSEventModifierFlagCommand;
    approveBtn.keycapHint = @"⌘↩";
    self.batchApprove = approveBtn;
    self.batchChecks = boxes;
    [self toggleBatchCheck:nil];

    [NSApp activateIgnoringOtherApps:YES];
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    NSInteger code = [NSApp runModalForWindow:panel];
    [panel orderOut:nil];

    NSMutableSet *unchecked=[NSMutableSet set];
    for (NSUInteger i=0;i<boxes.count;i++)
        if ([boxes[i] state]!=NSControlStateValueOn) [unchecked addObject:rows[i][@"comment_id"]];
    self.batchUnchecked=unchecked;
    self.batchChecks=nil; self.batchAll=nil; self.batchApprove=nil;
    if (code>=2000 && code-2000<rows.count) {
        self.verifyBatchReviewId = rid;
        self.verifyBatchItems = [rows mutableCopy];
        self.verifyBatchIndex = code - 2000;
        [self inspectPendingItem:rows[self.verifyBatchIndex]];
        return;
    }
    if (code!=NSAlertSecondButtonReturn) return;
    NSMutableArray *ids=[NSMutableArray array];
    for (NSUInteger i=0;i<boxes.count;i++)
        if ([boxes[i] state]==NSControlStateValueOn) [ids addObject:rows[i][@"comment_id"]];
    if (!ids.count) return;
    self.verifying=YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:@{@"client":@"accept_batch",@"id":rid,@"revision":list[@"revision"],@"items":ids}];
        dispatch_async(dispatch_get_main_queue(),^{
            self.verifying=NO;
            if ([reply[@"ok"] boolValue]) {
                [self clearVerifyBatch];
                [self syncPendingAfterDecision:reply[@"pending"] forReview:rid];
            }
            if (self.activeReview) [self refreshActiveReview:nil];
            if (self.showingHistory) [self showHistory:nil];
            if (![reply[@"ok"] boolValue]) { alert(L(@"验收未保存",@"Decision not saved"),reply[@"error"] ?: @""); return; }
            [self flashDockToast:[NSString stringWithFormat:L(@"已通过 %lu 条 · 剩余 %@ 条",@"Approved %lu · %@ left"),(unsigned long)ids.count,reply[@"remaining"]]];
        });
    });
}
- (void)loadBatchReview:(NSString *)rid {
    if (self.verifying || self.batchChecks || !rid.length) return;
    self.verifying=YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *list=[self bridge:@{@"client":@"verify_list",@"id":rid}];
        dispatch_async(dispatch_get_main_queue(),^{
            self.verifying=NO;
            if (![list[@"ok"] boolValue]) { alert(L(@"无法载入批注",@"Cannot load comments"),list[@"error"] ?: @""); return; }
            if ([list[@"items"] count]==1) [self inspectPendingItem:[list[@"items"] firstObject]];
            else [self showBatchReview:list];
        });
    });
}
// Keep the app, window, comment and report together across asynchronous capture.
- (void)finishVerification:(NSString *)error {
    if (error.length && self.pendingVerifyInfo && [self.pendingVerifyInfo[@"count"] integerValue]<=1) self.verifyUnavailable = YES;
    if (self.verifyUnavailable) [self layoutFloatingDock];
    self.verifying = NO;
    self.busy = NO;
    [self syncFloatingDock];
    if (self.verifyRestoreClient) [self.client makeKeyAndOrderFront:nil];
    if (self.verifySavedReason && self.verifyPanel) [self.verifyPanel makeKeyAndOrderFront:nil];
    self.verifySavedReason = nil;
    if (error.length) alert(L(@"验收已暂停", @"Verification paused"),error);
}
- (void)triggerPendingVerify:(id)sender {
    if (self.continuousAnnotating) [self stopContinuousAnnotation:nil];
    if (self.recPrepActive) [self cancelRecordingPrep:nil];
    if ([self.pendingVerifyInfo[@"count"] integerValue]>1) {
        [self loadBatchReview:self.pendingVerifyInfo[@"id"]];
        return;
    }
    [self inspectPendingItem:self.pendingVerifyInfo];
}
- (void)inspectPendingItem:(NSDictionary *)item {
    NSDictionary *autoRep = item[@"auto_report"];
    if ([autoRep isKindOfClass:NSDictionary.class] && [autoRep[@"ok"] boolValue]) {
        [self showVerifyModalForReport:autoRep];
        return;
    }
    if ([item[@"deliverable_kind"] isEqual:@"file"] || [item[@"manual_only"] boolValue]) {
        [self.verifyPanel orderOut:nil];
        NSString *rid = item[@"id"] ?: @"";
        BOOL inBatch = self.verifyBatchItems.count > 1 && [self.verifyBatchReviewId isEqualToString:rid];
        NSInteger prevIdx = self.verifyBatchIndex;
        NSAlert *a=arMakeAlert();
        BOOL video=[item[@"recording"] boolValue], file=[item[@"deliverable_kind"] isEqual:@"file"];
        BOOL canPlay=video && [item[@"video_path"] length];
        NSString *baseTitle = video ? L(@"核对录屏中的操作",@"Check the recorded interaction") :
            (file ? L(@"请直接核对交付物",@"Review the delivery directly") : L(@"请核对原批注",@"Check the original note"));
        a.messageText = inBatch
            ? [NSString stringWithFormat:@"%@ (%ld / %lu)", baseTitle, (long)prevIdx + 1, (unsigned long)self.verifyBatchItems.count]
            : baseTitle;
        NSString *tip=video ? L(@"回放原录屏，在修订后重复操作，再确认结果。",@"Play the original recording and repeat the steps after the fix.") :
            (file ? L(@"无法可靠匹配页面。打开最新文件核对后，可直接通过。",@"Page matching is uncertain. Open the latest file to check it before approving.") :
             L(@"没有可用的屏幕选区，请在历史中核对原批注。",@"No capture region is available. Check the original note in History."));
        a.informativeText=[NSString stringWithFormat:@"%@\n\n%@",item[@"note"] ?: @"",tip];
        [a addButtonWithTitle:L(@"稍后",@"Later")];
        [a addButtonWithTitle:canPlay ? L(@"播放录屏",@"Play Recording") : (file ? L(@"打开文件",@"Open File") : L(@"查看记录",@"History"))];
        [a addButtonWithTitle:inBatch ? L(@"通过并下一条",@"Approve & Next") : L(@"已核对，通过",@"Approve")];
        NSModalResponse result=[a runModal];
        if (result==NSAlertSecondButtonReturn) {
            if (canPlay) {
                if (![NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:item[@"video_path"]]]) [self showHistory:item[@"id"]];
            } else if (file) [self openReviewFile:item[@"id"] version:item[@"version"]];
            else [self showHistory:item[@"id"]];
        } else if (result==NSAlertThirdButtonReturn) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
                NSDictionary *reply=[self bridge:@{@"client":@"accept_verify",@"id":rid,@"comment_id":item[@"comment_id"],@"version":item[@"version"],@"revision":item[@"revision"] ?: @""}];
                NSDictionary *nextList = nil;
                if ([reply[@"ok"] boolValue] && [reply[@"pending"] isKindOfClass:NSDictionary.class]) {
                    nextList = [self bridge:@{@"client":@"verify_list",@"id":rid}];
                }
                dispatch_async(dispatch_get_main_queue(),^{
                    if ([reply[@"ok"] boolValue]) {
                        [self syncPendingAfterDecision:reply[@"pending"] forReview:rid];
                        if (self.showingHistory) [self showHistory:rid];
                        [self refreshActiveReview:nil];
                        NSArray *nextItems = [nextList[@"ok"] boolValue] && [nextList[@"items"] isKindOfClass:NSArray.class]
                                                 ? nextList[@"items"] : nil;
                        if (nextItems.count) {
                            [self advanceVerifyBatchWithItems:nextItems reviewId:rid preferredIndex:prevIdx
                                                        toast:[NSString stringWithFormat:L(@"✓ 已通过 · 剩余 %lu 条",@"✓ Approved · %lu left"),(unsigned long)nextItems.count]];
                            return;
                        }
                        [self clearVerifyBatch];
                        [self flashDockToast:inBatch ? L(@"✓ 全部批注验收通过",@"✓ All Fixes Verified") : L(@"已验收",@"Approved")];
                    } else {
                        alert(L(@"验收未保存",@"Decision not saved"),reply[@"error"] ?: @"");
                        [self refreshActiveReview:nil];
                        [self layoutFloatingDock];
                    }
                });
            });
        } else if ([self.pendingVerifyInfo[@"count"] integerValue]<=1) { self.verifyUnavailable=YES; [self layoutFloatingDock]; }
        return;
    }
    [self beginVerification:item reframe:NO];
}
- (void)recaptureVerify:(id)sender {
    [self beginVerification:self.verifyReport reframe:NO];
}
- (void)reframeVerify:(id)sender {
    [self beginVerification:self.verifyReport reframe:YES];
}
- (void)beginVerification:(NSDictionary *)anchor reframe:(BOOL)reframe {
    if (!anchor || self.busy || self.sending || self.verifying || self.recSession) return;
    if (![anchor[@"id"] length] || ![anchor[@"comment_id"] length] ||
        CGRectIsEmpty(arRectFromValues(anchor[@"screen_rect"])) || ![self ensureScreenPermission]) return;
    NSString *bundle=anchor[@"bundle_id"];
    if ([self blockedCapture:bundle]) {
        alert(L(@"验收已暂停", @"Verification paused"),L(@"此应用已禁止采集", @"Capture is blocked for this app."));
        return;
    }
    self.verifying=YES;
    self.verifyRestoreClient=self.client.isVisible;
    self.verifySavedReason=self.verifyPanel.isVisible ? self.verifyRejectField.stringValue : nil;
    [self.verifyPanel orderOut:nil];
    [self beginCaptureUI];
    NSRunningApplication *app=NSWorkspace.sharedWorkspace.frontmostApplication;
    if (bundle.length && ![app.bundleIdentifier isEqual:bundle])
        app=[NSRunningApplication runningApplicationsWithBundleIdentifier:bundle].firstObject;
    if (!app || app.terminated || app.processIdentifier==getpid() || [self blockedCapture:app.bundleIdentifier]) {
        [self finishVerification:L(@"请先打开原应用并切回原来的页面。", @"Open the original app and page first.")];
        return;
    }
    [app activateWithOptions:0];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,240*NSEC_PER_MSEC),dispatch_get_main_queue(),^{
        if (reframe) [self selectVerificationRegion:anchor app:app];
        else [self captureVerification:anchor app:app manual:NO];
    });
}
- (void)selectVerificationRegion:(NSDictionary *)anchor app:(NSRunningApplication *)app {
    if (NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier!=app.processIdentifier) {
        [self finishVerification:L(@"请切回原应用后重试。", @"Return to the original app and retry.")];
        return;
    }
    NSMutableDictionary *ui=[@{@"_verifying":@YES} mutableCopy];
    [NSApp activateIgnoringOtherApps:YES];
    NSRect selection=[self selectRegionForApp:app info:ui allowHover:NO];
    if (NSIsEmptyRect(selection)) { [self finishVerification:nil]; return; }
    CGRect old=arRectFromValues(anchor[@"screen_rect"]);
    if (fabs((selection.size.width/selection.size.height)/(old.size.width/old.size.height)-1)>.04) {
        [self finishVerification:L(@"新的区域宽高比相差超过 4%，请按原比例重新框选。", @"The shape changed by over 4%. Select the same proportions.")];
        return;
    }
    NSMutableDictionary *next=[anchor mutableCopy];
    next[@"screen_rect"]=arRectValues(NSRectToCGRect(selection));
    [app activateWithOptions:0];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,200*NSEC_PER_MSEC),dispatch_get_main_queue(),^{
        [self captureVerification:next app:app manual:YES];
    });
}
- (void)captureVerification:(NSDictionary *)anchor app:(NSRunningApplication *)app manual:(BOOL)manual {
    CGRect region=arRectFromValues(anchor[@"screen_rect"]);
    CGFloat scale=arScaleOfRegion(region);
    NSDictionary *window=arVisibleWindow(arVisibleWindows(),app.processIdentifier,region);
    if (app.terminated || NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier!=app.processIdentifier ||
        [self blockedCapture:app.bundleIdentifier]) {
        [self finishVerification:L(@"原应用不在前台，未截取任何画面。", @"The original app isn't in front. No screenshot was taken.")];
        return;
    }
    if (!scale || !window || (!manual && !arSameWindow(anchor,window,scale))) {
        if (manual) {
            [self finishVerification:L(@"请确保选区位于同一显示器上的一个窗口内，且没有被其他窗口遮住。", @"Select one visible window on a single display without overlaps.")];
            return;
        }
        if ([self.pendingVerifyInfo[@"count"] integerValue]<=1 && [anchor[@"comment_id"] isEqual:self.pendingVerifyInfo[@"comment_id"]])
            self.verifyUnavailable = YES;
        NSAlert *pause=arMakeAlert();
        pause.messageText=L(@"请重新定位原来的选区", @"Locate the original area again");
        pause.informativeText=L(@"无法确认原窗口、位置或显示比例。请检查页面和遮挡，框选后会先预览。", @"The window, position or scale could not be confirmed. Check the page and select again for a preview.");
        [pause addButtonWithTitle:L(@"重新框选", @"Select Area")];
        [pause addButtonWithTitle:L(@"取消", @"Cancel")];
        if ([pause runModal]!=NSAlertFirstButtonReturn) { [self finishVerification:nil]; return; }
        [app activateWithOptions:0];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,200*NSEC_PER_MSEC),dispatch_get_main_queue(),^{
            [self selectVerificationRegion:anchor app:app];
        });
        return;
    }
    NSMutableDictionary *geometry=[window mutableCopy];
    geometry[@"screen_rect"]=anchor[@"screen_rect"];
    geometry[@"scale"]=@(scale);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        // No temporary raw screenshot on disk. Abort on an in-flight app,
        // window, geometry or scale change before any encoding is submitted.
        CGImageRef cg=captureGlobalQuartzRectSCK(region);
        NSData *data=cg ? pngForCGImage(cg) : nil;
        if (cg) CGImageRelease(cg);
        dispatch_async(dispatch_get_main_queue(),^{
            NSDictionary *after=arVisibleWindow(arVisibleWindows(),app.processIdentifier,region);
            if (!data.length || app.terminated || [self blockedCapture:app.bundleIdentifier] ||
                NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier!=app.processIdentifier ||
                !arSameWindow(geometry,after,arScaleOfRegion(region))) {
                [self finishVerification:L(@"未能稳定截取原窗口，画面没有保存。请保持窗口在前台后重试。", @"No image saved. Keep the original window in front and try again.")];
                return;
            }
            [self submitVerificationImage:data anchor:anchor geometry:geometry manual:manual];
        });
    });
}
- (void)submitVerificationImage:(NSData *)data anchor:(NSDictionary *)anchor geometry:(NSDictionary *)geometry manual:(BOOL)manual {
    NSArray *masks=anchor[@"masks"];
    if ([anchor[@"has_masks"] boolValue] && !masks.count) {
        [self finishVerification:L(@"遮挡信息不完整，请重新打开历史。", @"Mask data missing. Reopen history.")];
        return;
    }
    if (manual || masks.count) {
        NSImage *image=[[NSImage alloc] initWithData:data];
        if (masks.count) {
            ARMarkupCanvas *cv=[[ARMarkupCanvas alloc] initWithFrame:NSMakeRect(0,0,520,300)];
            cv.image=image;
            for (NSArray *mask in masks) {
                ARMarkupShape *shape=[ARMarkupShape new];
                shape.tool=ARMarkupToolRedact;
                shape.startNorm=NSMakePoint([mask[0] doubleValue],1-[mask[1] doubleValue]);
                shape.endNorm=NSMakePoint([mask[2] doubleValue],1-[mask[3] doubleValue]);
                [cv.shapes addObject:shape];
            }
            image=[cv renderedImageMasksOnly:YES];
            data=image ? pngFor(image) : nil;
        }
        if (!image || !data.length) { [self finishVerification:L(@"无法生成预览", @"Could not create a preview")]; return; }
        NSAlert *a=arMakeAlert();
        a.messageText=L(@"确认验收画面", @"Check the comparison image");
        a.informativeText=masks.count ? L(@"遮挡沿用原来的相对位置。请确认敏感内容全部被覆盖后再保存。", @"Masks use the original relative positions. Check that private content is covered before saving.") :
            L(@"请确认这是原来的选区。确认后只在本机比较。", @"Check the original area. Comparison runs locally.");
        NSImageView *view=[[NSImageView alloc] initWithFrame:NSMakeRect(0,0,540,320)];
        view.image=image;
        view.imageScaling=NSImageScaleProportionallyUpOrDown;
        a.accessoryView=view;
        [a addButtonWithTitle:L(@"取消", @"Cancel")];
        [a addButtonWithTitle:L(@"保存并比较", @"Save and Compare")];
        if ([a runModal]!=NSAlertSecondButtonReturn) { [self finishVerification:nil]; return; }
    }
    NSDictionary *payload=@{@"client":@"verify_capture",@"id":anchor[@"id"],@"comment_id":anchor[@"comment_id"],
        @"report_id":anchor[@"report_id"] ?: @"", @"anchor":geometry,@"png":[data base64EncodedStringWithOptions:0]};
    [self performClientAction:payload done:^(NSDictionary *reply) {
        if (![reply[@"ok"] boolValue]) {
            [self finishVerification:reply[@"error"] ?: L(@"无法比较截图", @"Could not compare images")];
            return;
        }
        self.verifying=NO;
        self.busy=NO;
        if ([self.pendingVerifyInfo[@"count"] integerValue]<=1 && [self.pendingVerifyInfo[@"comment_id"] isEqual:anchor[@"comment_id"]]) {
            self.pendingVerifyInfo=nil;
            [self layoutFloatingDock];
        }
        [self showVerifyModalForReport:reply];
        if (self.verifySavedReason) self.verifyRejectField.stringValue=self.verifySavedReason;
        self.verifySavedReason=nil;
        [self syncFloatingDock];
    }];
}
- (void)ignoreVerificationRegions:(ARActionButton *)button {
    NSDictionary *report=self.verifyReport;
    NSImage *image=self.verifyCompareView.afterImage;
    if (self.verifying || !image || ![report[@"report_id"] length]) return;
    CGFloat W = 592.0, H = 486.0;
    NSPanel *panel = [[NSPanel alloc]
        initWithContentRect:NSMakeRect(0, 0, W, H)
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView
                    backing:NSBackingStoreBuffered
                      defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.level = MAX(NSFloatingWindowLevel, NSApp.keyWindow.level + 1);
    panel.hasShadow = YES;

    ARSheet *root = [[ARSheet alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    panel.contentView = root;

    iconBadge(root, @"rectangle.dashed", arAccentBlue(), NSMakeRect(20, 20, 32, 32));
    NSTextField *hdr = caption(root, L(@"忽略动态区域", @"Ignore dynamic areas"),
                               NSMakeRect(62, 18, W - 82, 22), 16.0, YES);
    hdr.font = [NSFont systemFontOfSize:16.0 weight:NSFontWeightBold];
    caption(root,
            L(@"拖动或点两个角排除计时器等变化，只影响差异计算，不会遮挡原图。",
              @"Drag or click two corners to exclude dynamic areas like timers. The image stays visible."),
            NSMakeRect(62, 42, W - 82, 17), 12.0, NO);
    hairline(root, 0, 68, W);

    ARDynamicBox *stage = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 80, W - 40, 304)];
    stage.cornerRadius = 10.0;
    stage.bgColor = arStageBg();
    stage.borderColor = arCardBorder();
    stage.borderWidth = 1.0;
    stage.wantsLayer = YES;
    stage.layer.cornerRadius = 10.0;
    stage.layer.masksToBounds = YES;
    [root addSubview:stage];

    NSImageView *view=[[NSImageView alloc] initWithFrame:NSInsetRect(stage.bounds, 8, 8)];
    view.image=image;
    view.imageScaling=NSImageScaleProportionallyUpOrDown;
    [stage addSubview:view];
    ARRegions *overlay=[[ARRegions alloc] initWithFrame:view.frame];
    overlay.diffMode=YES;
    overlay.mediaSize=image.size;
    [overlay.regions addObjectsFromArray:report[@"ignore_regions"] ?: @[]];
    [stage addSubview:overlay];

    NSTextField *hint = caption(root, @"", NSMakeRect(22, 396, W - 144, 18), 12.0, NO);
    hint.textColor = NSColor.secondaryLabelColor;
    ARActionButton *undo = actionBtn(root, L(@"撤销", @"Undo"), NSMakeRect(W - 114, 391, 94, 28),
                                     overlay, @selector(undoRegion:), ARBtnSecondary, @"arrow.uturn.backward");
    undo.cornerRadius = 7.5;

    ARDynamicBox *foot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, H - 58, W, 58)];
    foot.flippedCoords = YES;
    foot.bgColor = arCardBg();
    [root addSubview:foot];
    hairline(foot, 0, 0, W);

    ARActionButton *cancelBtn = actionBtn(foot, L(@"取消", @"Cancel"),
                                          NSMakeRect(20, 14, 76, 30), self, @selector(finishEvidence:),
                                          ARBtnSecondary, nil);
    cancelBtn.tag = NSAlertSecondButtonReturn;
    cancelBtn.cornerRadius = 8.0;
    cancelBtn.keyEquivalent = @"\e";

    CGFloat cmpW = arUseEnglish() ? 168.0 : 134.0;
    ARActionButton *apply = actionBtn(foot, L(@"重新比较", @"Compare Again"),
                                      NSMakeRect(W - 20 - cmpW, 14, cmpW, 30), self, @selector(finishEvidence:),
                                      ARBtnPrimary, @"checkmark.circle.fill");
    apply.tag = NSAlertFirstButtonReturn;
    apply.cornerRadius = 8.5;
    apply.keyEquivalent = @"\r";
    apply.keyEquivalentModifierMask = NSEventModifierFlagCommand;
    apply.keycapHint = @"⌘↩";

    __weak ARRegions *weakOverlay=overlay;
    overlay.onChange=^{
        ARRegions *o=weakOverlay;
        hint.stringValue=o.selecting ? L(@"请选择另一个角（Esc 取消当前框）", @"Select the other corner (Esc cancels)") :
            [NSString stringWithFormat:L(@"已忽略 %ld 处 · 方向键移动，空格选角", @"%ld excluded · Arrows to move, Space to set a corner"),(long)o.regions.count];
        undo.enabled=o.selecting || o.regions.count;
        apply.enabled=!o.selecting;
        [undo setNeedsDisplay:YES];
        [apply setNeedsDisplay:YES];
    };
    [overlay invalidateRegions];
    panel.initialFirstResponder=overlay;
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:overlay];
    NSModalResponse answer=[NSApp runModalForWindow:panel];
    [panel orderOut:nil];
    overlay.onChange=nil;
    if (answer!=NSAlertFirstButtonReturn || overlay.selecting ||
        [overlay.regions isEqual:report[@"ignore_regions"]]) return;
    self.verifying=YES;
    button.enabled=NO;
    [self performClientAction:@{@"client":@"verify_ignore",@"id":report[@"id"],@"comment_id":report[@"comment_id"],
                         @"report_id":report[@"report_id"],@"ignore_regions":[overlay.regions copy]}
        done:^(NSDictionary *result) {
        self.verifying=NO;
        button.enabled=YES;
        if (![result[@"ok"] boolValue]) {
            alert(L(@"未能更新比较", @"Comparison could not be updated"),result[@"error"] ?: @"");
            return;
        }
        if (self.verifyReport!=report || !self.verifyPanel.isVisible) return;
        NSString *draft=self.verifyRejectField.stringValue;
        [self showVerifyModalForReport:result];
        self.verifyRejectField.stringValue=draft;
        [self toggleVerifyDiff:self.verifyDiffBtn];
    }];
}

- (void)zoomDocumentProof:(NSButton *)sender {
    CGFloat latest = 1.0;
    self.verifyPageSyncing = YES;
    for (NSScrollView *page in self.verifyPages) {
        CGFloat m = sender.tag == 0 ? 1 : MIN(6, MAX(1, page.magnification * (sender.tag > 0 ? 1.5 : 1/1.5)));
        NSRect visible = page.documentVisibleRect;
        [page setMagnification:m centeredAtPoint:NSMakePoint(NSMidX(visible), NSMidY(visible))];
        latest = m;
    }
    self.verifyPageSyncing = NO;
    if (self.verifyZoomResetBtn) {
        self.verifyZoomResetBtn.title = [NSString stringWithFormat:@"%ld%%", (long)llround(latest * 100.0)];
        [self.verifyZoomResetBtn setNeedsDisplay:YES];
    }
}

- (void)showProofPageMenu:(ARActionButton *)sender {
    NSDictionary *rep = self.verifyReport;
    NSInteger side = sender.tag; // 0 = before, 1 = after
    NSInteger total = [rep[side ? @"page_count" : @"before_count"] integerValue];
    NSInteger current = [rep[side ? @"after_page" : @"page"] integerValue];
    if (total <= 1) return;
    NSMenu *menu = [[NSMenu alloc] initWithTitle:@""];
    NSString *prefix = side ? L(@"修改后", @"After") : L(@"修改前", @"Before");
    for (NSInteger n = 1; n <= total; n++) {
        BOOL candidate = side && [rep[@"requires_page_check"] boolValue] &&
                         [rep[@"candidate_pages"] containsObject:@(n)];
        NSString *itemTitle = [NSString stringWithFormat:L(@"%@ · 第 %ld 页", @"%@ · Page %ld"), prefix, (long)n];
        if (candidate) itemTitle = [itemTitle stringByAppendingString:L(@"（候选）", @" (suggested)")];
        NSMenuItem *mi = [[NSMenuItem alloc] initWithTitle:itemTitle action:@selector(selectProofPageMenuItem:) keyEquivalent:@""];
        mi.target = self;
        mi.tag = side * 10000 + n;
        mi.state = (n == current) ? NSControlStateValueOn : NSControlStateValueOff;
        [menu addItem:mi];
    }
    [menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, -4) inView:sender];
}

- (void)selectProofPageMenuItem:(NSMenuItem *)sender {
    NSDictionary *rep = self.verifyReport;
    NSInteger side = sender.tag / 10000;
    NSInteger selected = sender.tag % 10000;
    NSInteger current = [rep[side ? @"after_page" : @"page"] integerValue];
    if (selected == current || self.verifying) return;
    NSInteger page = side ? selected : [rep[@"after_page"] integerValue];
    NSInteger before = side ? [rep[@"page"] integerValue] : selected;
    self.verifying = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSDictionary *reply = [self bridge:@{@"client":@"verify_page",@"id":rep[@"id"],@"comment_id":rep[@"comment_id"],@"report_id":rep[@"report_id"],@"page":@(page),@"before":@(before)}];
        dispatch_async(dispatch_get_main_queue(), ^{
            self.verifying = NO;
            [self refreshActiveReview:nil];
            if (self.verifyReport != rep || !self.verifyPanel.isVisible) return;
            if (![reply[@"ok"] boolValue]) { alert(L(@"无法切换页面", @"Cannot change page"), reply[@"error"] ?: @""); return; }
            NSString *draft = self.verifyRejectField.stringValue;
            [self showVerifyModalForReport:reply];
            self.verifyRejectField.stringValue = draft;
        });
    });
}

- (void)openProofAnnotation:(id)sender {
    NSString *path=self.verifyReport[@"annotation_path"];
    if (path.length && [path.pathExtension.lowercaseString isEqual:@"png"])
        [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:path]];
}

- (void)toggleVerifySideBySide:(ARActionButton *)sender {
    if (!self.verifyCompareView) return;
    self.verifyCompareView.sideBySide = !self.verifyCompareView.sideBySide;
    if (self.verifyCompareView.sideBySide && self.verifyCompareView.showDiff) {
        self.verifyCompareView.showDiff = NO;
        self.verifyDiffBtn.activeState = NO;
        [self.verifyDiffBtn setNeedsDisplay:YES];
    }
    sender.activeState = self.verifyCompareView.sideBySide;
    sender.title = self.verifyCompareView.sideBySide ? L(@"滑块", @"Slider") : L(@"并排", @"2-Up");
    [sender setNeedsDisplay:YES];
    [self.verifyCompareView setNeedsDisplay:YES];
    [self.verifyCompareView.window invalidateCursorRectsForView:self.verifyCompareView];
    arHaptic(NSHapticFeedbackPatternAlignment);
}

- (void)toggleVerifyDiff:(ARActionButton *)sender {
    if (self.verifyPages.count==2) {
        NSImageView *right=(NSImageView *)self.verifyPages.lastObject.documentView;
        sender.activeState=!sender.activeState;
        right.image=sender.activeState ? self.verifyCompareView.diffImage : self.verifyCompareView.afterImage;
        [sender setNeedsDisplay:YES];
        return;
    }
    if (!self.verifyCompareView)
        return;
    self.verifyCompareView.showDiff = !self.verifyCompareView.showDiff;
    if (self.verifyCompareView.showDiff && self.verifyCompareView.sideBySide) {
        self.verifyCompareView.sideBySide = NO;
        self.verifyLayoutBtn.activeState = NO;
        [self.verifyLayoutBtn setNeedsDisplay:YES];
    }
    sender.activeState = self.verifyCompareView.showDiff;
    [sender setNeedsDisplay:YES];
    [self.verifyCompareView setNeedsDisplay:YES];
    [self.verifyCompareView.window invalidateCursorRectsForView:self.verifyCompareView];
    arHaptic(NSHapticFeedbackPatternAlignment);
}

- (void)selectProofPage:(NSPopUpButton *)sender {
    NSDictionary *rep=self.verifyReport;
    NSInteger selected=sender.indexOfSelectedItem+1;
    NSInteger current=[rep[sender.tag ? @"after_page" : @"page"] integerValue];
    [sender selectItemAtIndex:current-1];
    if (selected==current || self.verifying) return;
    NSInteger page=sender.tag ? selected : [rep[@"after_page"] integerValue];
    NSInteger before=sender.tag ? [rep[@"page"] integerValue] : selected;
    self.verifying=YES;
    sender.enabled=NO;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:@{@"client":@"verify_page",@"id":rep[@"id"],@"comment_id":rep[@"comment_id"],@"report_id":rep[@"report_id"],@"page":@(page),@"before":@(before)}];
        dispatch_async(dispatch_get_main_queue(),^{
            self.verifying=NO;
            sender.enabled=YES;
            [self refreshActiveReview:nil];
            if (self.verifyReport!=rep || !self.verifyPanel.isVisible) return;
            if (![reply[@"ok"] boolValue]) { alert(L(@"无法切换页面",@"Cannot change page"),reply[@"error"] ?: @""); return; }
            NSString *draft=self.verifyRejectField.stringValue;
            [self showVerifyModalForReport:reply];
            self.verifyRejectField.stringValue=draft;
        });
    });
}
- (void)clearPendingVerifyIfMatching:(NSString *)rid {
    if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        [self syncFloatingDock];
    }
}
- (void)acceptVerifyNow:(id)sender {
    if (self.verifying) return;
    NSDictionary *report=self.verifyReport;
    NSString *version=report[@"report_id"] ?: @"";
    NSString *cid = self.verifyReport[@"comment_id"] ?: @"";
    NSString *rid = self.verifyReport[@"id"] ?: @"";
    if (!rid.length) {
        [self.verifyPanel orderOut:nil];
        return;
    }
    BOOL hadBatch = self.verifyBatchItems.count > 1 && [self.verifyBatchReviewId isEqualToString:rid];
    NSInteger prevIdx = self.verifyBatchIndex;
    self.verifying = YES;
    self.verifyAcceptBtn.enabled = NO;
    self.verifyRejectBtn.enabled = NO;
    [self.verifyAcceptBtn setNeedsDisplay:YES];
    [self.verifyRejectBtn setNeedsDisplay:YES];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *result = [self bridge:@{@"client" : @"accept_verify", @"id" : rid, @"comment_id":cid, @"report_id":version}];
      NSDictionary *nextList = nil;
      if ([result[@"ok"] boolValue] && [result[@"pending"] isKindOfClass:NSDictionary.class]) {
          nextList = [self bridge:@{@"client" : @"verify_list", @"id" : rid}];
      }
      dispatch_async(dispatch_get_main_queue(), ^{
        self.verifying = NO;
        if (![result[@"ok"] boolValue]) {
            self.verifyAcceptBtn.enabled = YES;
            self.verifyRejectBtn.enabled = YES;
            [self.verifyAcceptBtn setNeedsDisplay:YES];
            [self.verifyRejectBtn setNeedsDisplay:YES];
            if (version.length && self.verifyReport==report) [self.verifyPanel makeKeyAndOrderFront:nil];
            alert(L(@"验收未保存", @"Decision not saved"),result[@"error"] ?: @"");
            return;
        }
        [self syncPendingAfterDecision:result[@"pending"] forReview:rid];
        if (self.showingHistory)
            [self showHistory:nil];
        if (self.activeReview)
            [self refreshActiveReview:nil];
        NSArray *nextItems = [nextList[@"ok"] boolValue] && [nextList[@"items"] isKindOfClass:NSArray.class]
                                 ? nextList[@"items"] : nil;
        if (nextItems.count) {
            [self advanceVerifyBatchWithItems:nextItems reviewId:rid preferredIndex:prevIdx
                                        toast:[NSString stringWithFormat:L(@"✓ 已通过 · 剩余 %lu 条", @"✓ Approved · %lu left"), (unsigned long)nextItems.count]];
            return;
        }
        [self clearVerifyBatch];
        [self.verifyPanel orderOut:nil];
        self.hasUnverifiedDesktopBatch = YES;
        self.lastNotifiedVerifyId = nil;
        [self ensureVerifyPollTimer];
        [self flashDockToast:hadBatch ? L(@"✓ 全部批注验收通过", @"✓ All Fixes Verified")
                                      : L(@"✓ 视觉验收通过", @"✓ Visual Fix Verified")];
      });
    });
}

- (void)rejectVerifyNow:(id)sender {
    if (self.verifying) return;
    NSDictionary *report=self.verifyReport;
    NSString *version=report[@"report_id"] ?: @"";
    NSString *cid = self.verifyReport[@"comment_id"] ?: @"";
    NSString *rid = self.verifyReport[@"id"] ?: @"";
    NSString *reason = self.verifyRejectField.stringValue ?: @"";
    NSString *tgt = self.target ?: @"";
    if (!rid.length) {
        [self.verifyPanel orderOut:nil];
        return;
    }
    NSInteger prevIdx = self.verifyBatchIndex;
    self.verifying = YES;
    self.verifyAcceptBtn.enabled = NO;
    self.verifyRejectBtn.enabled = NO;
    [self.verifyAcceptBtn setNeedsDisplay:YES];
    [self.verifyRejectBtn setNeedsDisplay:YES];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *rep = [self bridge:@{
          @"client" : @"reject_verify", @"comment_id":cid, @"report_id":version,
          @"id" : rid,
          @"reason" : reason,
          @"target" : tgt
      }];
      NSDictionary *nextList = nil;
      if ([rep[@"ok"] boolValue] && [rep[@"pending"] isKindOfClass:NSDictionary.class]) {
          nextList = [self bridge:@{@"client" : @"verify_list", @"id" : rid}];
      }
      dispatch_async(dispatch_get_main_queue(), ^{
        self.verifying = NO;
        NSString *delivery = rep[@"delivery"] ?: @"";
        BOOL sentToAgent = [delivery isEqual:@"sent"] || [delivery isEqual:@"queued"] || [delivery isEqual:@"launched"];
        if (rep[@"markdown"] || rep[@"message"]) {
            self.lastSentMarkdown = rep[@"markdown"] ?: rep[@"message"];
            [self updateLabel];
        }
        if (![rep[@"ok"] boolValue]) {
            self.verifyAcceptBtn.enabled = YES;
            self.verifyRejectBtn.enabled = YES;
            [self.verifyAcceptBtn setNeedsDisplay:YES];
            [self.verifyRejectBtn setNeedsDisplay:YES];
            if (!rep[@"id"] && self.verifyReport==report) [self.verifyPanel makeKeyAndOrderFront:nil];
            alert(L(@"打回重修未送达", @"Reject delivery failed"),
                  rep[@"delivery_error"] ?: rep[@"error"] ?: L(@"请检查目标会话", @"Check the target conversation"));
            return;
        }
        [self syncPendingAfterDecision:rep[@"pending"] forReview:rid];
        if (!sentToAgent) {
            NSString *clip = rep[@"markdown"] ?: rep[@"message"] ?: @"";
            if (clip.length) {
                [NSPasteboard.generalPasteboard clearContents];
                [NSPasteboard.generalPasteboard setString:clip forType:NSPasteboardTypeString];
            }
        } else {
            self.lastNotifiedVerifyId = nil;
            self.hasUnverifiedDesktopBatch = YES;
            [self ensureVerifyPollTimer];
        }
        if (self.showingHistory)
            [self showHistory:nil];
        if (self.activeReview)
            [self refreshActiveReview:nil];
        NSArray *nextItems = [nextList[@"ok"] boolValue] && [nextList[@"items"] isKindOfClass:NSArray.class]
                                 ? nextList[@"items"] : nil;
        if (nextItems.count) {
            NSString *msg = sentToAgent
                ? [NSString stringWithFormat:L(@"↺ 已打回重修 · 剩余 %lu 条", @"↺ Rejected · %lu left"), (unsigned long)nextItems.count]
                : [NSString stringWithFormat:L(@"✓ 已复制重修说明 · 剩余 %lu 条", @"✓ Copied Reject MD · %lu left"), (unsigned long)nextItems.count];
            [self advanceVerifyBatchWithItems:nextItems reviewId:rid preferredIndex:prevIdx toast:msg];
            return;
        }
        [self clearVerifyBatch];
        [self.verifyPanel orderOut:nil];
        if (sentToAgent) {
            [self flashDockToast:[delivery isEqual:@"queued"] ? L(@"打回意见已排队",@"Revision request queued") : L(@"↺ 已打回让 AI 重修", @"↺ Sent Diff Back to AI")];
        } else {
            [self flashDockToast:L(@"✓ 已复制重修说明 MD", @"✓ Copied Reject MD")];
        }
      });
    });
}

- (void)showVerifyModalForReport:(NSDictionary *)rep {
    self.verifyReport = rep;
    NSString *repRid = rep[@"id"] ?: @"";
    NSString *repCid = rep[@"comment_id"] ?: @"";
    if (self.verifyBatchReviewId.length && ![self.verifyBatchReviewId isEqualToString:repRid]) {
        [self clearVerifyBatch];
    } else if (self.verifyBatchItems.count && repCid.length) {
        for (NSUInteger i = 0; i < self.verifyBatchItems.count; i++) {
            NSDictionary *row = self.verifyBatchItems[i];
            if ([row[@"comment_id"] isEqualToString:repCid]) {
                self.verifyBatchIndex = (NSInteger)i;
                NSMutableDictionary *updated = [row mutableCopy];
                updated[@"auto_report"] = rep;
                self.verifyBatchItems[i] = updated;
                break;
            }
        }
    }
    BOOL inBatch = self.verifyBatchItems.count > 1 && [self.verifyBatchReviewId isEqualToString:repRid];
    NSInteger batchIdx = self.verifyBatchIndex;
    NSUInteger batchCount = self.verifyBatchItems.count;
    BOOL pages=[rep[@"comparison_scope"] isEqual:@"page"];
    self.verifyPages=nil;
    NSSize available=(NSScreen.mainScreen ?: NSScreen.screens.firstObject).visibleFrame.size;
    CGFloat W = pages ? MIN(1080,MAX(660,available.width-64)) : 660;
    CGFloat H = pages ? MIN(945,MAX(580,available.height-54)) : 580;
    CGFloat stageH=H-260;
    if (!self.verifyPanel) {
        VerifyPanel *p = [[VerifyPanel alloc]
            initWithContentRect:NSMakeRect(0, 0, W, H)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskFullSizeContentView
                        backing:NSBackingStoreBuffered
                          defer:NO];
        p.titleVisibility = NSWindowTitleHidden;
        p.titlebarAppearsTransparent = YES;
        p.movableByWindowBackground = YES;
        p.level = NSFloatingWindowLevel;
        p.hasShadow = YES;
        self.verifyPanel = p;
    }
    __weak Desk *weakSelf = self;
    ((VerifyPanel *)self.verifyPanel).onNavigate = ^(NSInteger delta) {
        if (delta < 0) [weakSelf verifyPrevItem:nil];
        else if (delta > 0) [weakSelf verifyNextItem:nil];
    };
    ((VerifyPanel *)self.verifyPanel).onAccept = ^BOOL {
        Desk *s = weakSelf;
        if (!s || s.verifying || !s.verifyAcceptBtn.enabled) return NO;
        if (s.verifyRejectField.stringValue.length) return NO;
        [s acceptVerifyNow:nil];
        return YES;
    };
    BOOL wasVisible = self.verifyPanel.isVisible;
    NSSize prevSz = wasVisible ? self.verifyPanel.contentView.bounds.size : NSZeroSize;
    [self.verifyPanel setContentSize:NSMakeSize(W,H)];
    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    self.verifyPanel.contentView = bg;

    NSString *verdict = rep[@"verdict"] ?: @"changed";
    BOOL changed = [verdict isEqual:@"changed"];
    NSColor *vTint = changed ? arAccentBlue() : NSColor.systemOrangeColor;
    iconBadge(bg, changed ? @"rectangle.split.2x1" : @"exclamationmark.triangle.fill", vTint,
              NSMakeRect(20, H - 66, 30, 30));

    NSTextField *tLbl =
        [NSTextField labelWithString:L(@"视觉验收 · Before / After", @"Visual Verification · Before / After")];
    tLbl.frame = NSMakeRect(58, H - 54, 290, 20);
    tLbl.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    tLbl.textColor = NSColor.labelColor;
    [bg addSubview:tLbl];

    NSString *sumText = rep[@"summary"] ?: @"";
    if (arUseEnglish() && rep[@"changed_pct"] && rep[@"ssim"]) {
        double sv = [rep[@"ssim"] doubleValue];
        sumText = [NSString stringWithFormat:@"Region changed %.1f%% · Structure %.1f%%",
                                             [rep[@"changed_pct"] doubleValue],
                                             sv <= 1.0 ? sv * 100.0 : sv];
    }
    if (pages) sumText=[NSString stringWithFormat:L(@"第 %@ 页整页对照 · 排版变化时请核对页码", @"Page %@ · Check page numbering after reflow"),rep[@"page"]];
    if (pages && rep[@"after_page"]) {
        NSString *mode=[rep[@"page_match"] isEqual:@"manual"] ? L(@"手动选择",@"Selected") :
            [rep[@"page_match"] isEqual:@"content"] ? L(@"按内容匹配",@"Matched by content") : L(@"候选页，请核对",@"Check suggested pages");
        sumText=[NSString stringWithFormat:L(@"原第 %@ 页 → 新第 %@ 页 · %@",@"Page %@ → %@ · %@"),rep[@"page"],rep[@"after_page"],mode];
    }
    NSTextField *sLbl = [NSTextField labelWithString:sumText];
    sLbl.toolTip = sLbl.stringValue;
    sLbl.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    sLbl.textColor = [rep[@"requires_page_check"] boolValue] ? NSColor.systemOrangeColor : vTint;
    sLbl.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:sLbl];

    ARActionButton *diffBtn =
        actionBtn(bg, L(@"Diff 热图", @"Diff Map"), NSMakeRect(W - 114, H - 63, 94, 28), self,
                  @selector(toggleVerifyDiff:), ARBtnSecondary, @"square.on.square.dashed");
    diffBtn.cornerRadius = 8;
    self.verifyDiffBtn = diffBtn;

    CGFloat leftActionX = W - 114;
    if (!pages) {
        CGFloat sbsW = arUseEnglish() ? 80.0 : 76.0;
        leftActionX -= (sbsW + 8);
        ARActionButton *sbsBtn =
            actionBtn(bg, L(@"并排", @"2-Up"), NSMakeRect(leftActionX, H - 63, sbsW, 28), self,
                      @selector(toggleVerifySideBySide:), ARBtnSecondary, @"rectangle.split.2x1");
        sbsBtn.cornerRadius = 8;
        sbsBtn.toolTip = L(@"切换滑块对比 / 左右并排视图", @"Toggle slider vs 2-up side-by-side view");
        self.verifyLayoutBtn = sbsBtn;
    } else {
        self.verifyLayoutBtn = nil;
    }

    NSUInteger ignored=[rep[@"ignore_regions"] count];
    NSString *ignoreTitle=ignored ? [NSString stringWithFormat:L(@"已忽略 %lu 处", @"Ignoring %lu"),(unsigned long)ignored] :
        L(@"忽略区域", @"Ignore");
    CGFloat ignW = arUseEnglish() ? 104.0 : 108.0;
    ARActionButton *ignore=actionBtn(bg,ignoreTitle,NSMakeRect(leftActionX - ignW - 8, H - 63, ignW, 28),self,
        @selector(ignoreVerificationRegions:),ARBtnSecondary,@"rectangle.dashed");
    ignore.hidden=pages;
    if (pages && [rep[@"annotation_path"] length])
        actionBtn(bg,L(@"原批注截图",@"Original Crop"),NSMakeRect(W-258,H-63,136,28),self,
                  @selector(openProofAnnotation:),ARBtnSecondary,@"photo");
    ignore.enabled=[rep[@"report_id"] length]>0;
    ignore.toolTip=L(@"只影响差异计算，截图内容仍可见", @"Only affects the comparison. The screenshot remains visible.");
    sLbl.frame=NSMakeRect(58,H-72,MAX(120, (pages ? W - 325 : leftActionX - ignW - 76)),16);
    NSString *original=rep[@"note"] ?: @"";
    ARDynamicBox *quoteBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, H - 110, W - 40, 30)];
    quoteBar.cornerRadius = 8.0;
    quoteBar.bgColor = arSubtleSurface();
    quoteBar.borderColor = arCardBorder();
    quoteBar.borderWidth = 0.85;
    [bg addSubview:quoteBar];
    CGFloat qbW = W - 40;
    CGFloat navReserve = 0;
    if (inBatch) {
        CGFloat listW = arUseEnglish() ? 54.0 : 54.0;
        CGFloat listX = qbW - listW - 5;
        ARActionButton *listBtn =
            actionBtn(quoteBar, L(@"列表", @"List"), NSMakeRect(listX, 4, listW, 22), self,
                      @selector(verifyBackToList:), ARBtnSubtle, @"list.bullet");
        listBtn.cornerRadius = 6;
        listBtn.font = [NSFont systemFontOfSize:11 weight:NSFontWeightMedium];
        listBtn.symbolPointSize = 10.0;
        listBtn.toolTip = L(@"返回全部待验收列表", @"Back to pending list");

        ARDynamicBox *qSep = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(listX - 5, 7, 1, 16)];
        qSep.bgColor = arHairlineColor();
        [quoteBar addSubview:qSep];

        CGFloat nextX = listX - 5 - 24 - 2;
        ARActionButton *nextBtn =
            actionBtn(quoteBar, @"", NSMakeRect(nextX, 4, 24, 22), self, @selector(verifyNextItem:),
                      ARBtnSubtle, @"chevron.right");
        nextBtn.cornerRadius = 6;
        nextBtn.symbolPointSize = 10.0;
        nextBtn.enabled = (batchIdx + 1 < (NSInteger)batchCount);
        nextBtn.toolTip = L(@"下一条待验收批注 (⌘])", @"Next pending comment (⌘])");

        CGFloat idxW = 42.0;
        CGFloat idxX = nextX - idxW - 1;
        NSTextField *idxLbl = [NSTextField
            labelWithString:[NSString stringWithFormat:@"%ld / %lu", (long)batchIdx + 1,
                                                       (unsigned long)batchCount]];
        idxLbl.frame = NSMakeRect(idxX, 6, idxW, 17);
        idxLbl.alignment = NSTextAlignmentCenter;
        idxLbl.font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightSemibold];
        idxLbl.textColor = arAccentBlue();
        [quoteBar addSubview:idxLbl];

        CGFloat prevX = idxX - 24 - 1;
        ARActionButton *prevBtn =
            actionBtn(quoteBar, @"", NSMakeRect(prevX, 4, 24, 22), self, @selector(verifyPrevItem:),
                      ARBtnSubtle, @"chevron.left");
        prevBtn.cornerRadius = 6;
        prevBtn.symbolPointSize = 10.0;
        prevBtn.enabled = (batchIdx > 0);
        prevBtn.toolTip = L(@"上一条待验收批注 (⌘[)", @"Previous pending comment (⌘[)");

        navReserve = qbW - prevX + 8;
    }
    if (original.length) {
        NSString *badgeTxt = L(@"原批注", @"Request");
        CGFloat bw = arUseEnglish() ? 60.0 : 48.0;
        pillBadge(quoteBar, badgeTxt, NSMakeRect(8, 5, bw, 20),
                  arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.12]);
        NSTextField *note = [NSTextField labelWithString:original];
        note.frame = NSMakeRect(14 + bw, 6, MAX(80, qbW - 24 - bw - navReserve), 18);
        note.font = [NSFont systemFontOfSize:12.5 weight:NSFontWeightRegular];
        note.textColor = NSColor.labelColor;
        note.lineBreakMode = NSLineBreakByTruncatingTail;
        note.maximumNumberOfLines = 1;
        note.toolTip = original;
        note.selectable = YES;
        [quoteBar addSubview:note];
    } else {
        NSTextField *note = [NSTextField labelWithString:
            L(@"拖动滑块或按左右方向键查看修改，空格切换前后。",
              @"Use arrows or drag to compare. Space toggles between images.")];
        note.frame = NSMakeRect(10, 6, MAX(80, qbW - 20 - navReserve), 18);
        note.font = [NSFont systemFontOfSize:12.0 weight:NSFontWeightRegular];
        note.textColor = NSColor.secondaryLabelColor;
        note.lineBreakMode = NSLineBreakByTruncatingTail;
        note.maximumNumberOfLines = 1;
        [quoteBar addSubview:note];
    }
    ARDynamicBox *stageFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 134, W - 40, stageH)];
    stageFrame.cornerRadius = 10;
    stageFrame.bgColor = NSColor.clearColor;
    stageFrame.wantsLayer = YES;
    stageFrame.layer.cornerRadius = 10;
    stageFrame.layer.masksToBounds = YES;
    ARCompareView *cmp = [[ARCompareView alloc] initWithFrame:NSMakeRect(0, 0, W - 40, 320)];
    if ([rep[@"before_path"] length])
        cmp.beforeImage = [[NSImage alloc] initWithContentsOfFile:rep[@"before_path"]];
    if ([rep[@"after_path"] length])
        cmp.afterImage = [[NSImage alloc] initWithContentsOfFile:rep[@"after_path"]];
    if ([rep[@"diff_path"] length])
        cmp.diffImage = [[NSImage alloc] initWithContentsOfFile:rep[@"diff_path"]];
    if (pages) {
        if (!cmp.beforeImage || !cmp.afterImage) {
            alert(@"AgentReview",L(@"页面已失效，请重新打开历史。",@"Page unavailable. Reopen history."));
            return;
        }
        NSMutableArray<NSScrollView *> *views=[NSMutableArray array];
        CGFloat width=floor((W-52)/2);
        CGFloat hdrH = 36.0;
        NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.745 green:0.345 blue:0.025 alpha:1.0],
                                          [NSColor colorWithRed:0.992 green:0.765 blue:0.220 alpha:1.0]);
        for (int i=0;i<2;i++) {
            CGFloat x=i*(width+12);
            ARDynamicBox *pageCard = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(x, 0, width, stageH)];
            pageCard.cornerRadius = 10.0;
            pageCard.bgColor = arStageBg();
            pageCard.borderColor = arCardBorder();
            pageCard.borderWidth = 1.0;
            pageCard.wantsLayer = YES;
            pageCard.layer.cornerRadius = 10.0;
            pageCard.layer.masksToBounds = YES;
            [stageFrame addSubview:pageCard];

            ARDynamicBox *hdrBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, stageH - hdrH, width, hdrH)];
            hdrBar.bgColor = arCardBg();
            [pageCard addSubview:hdrBar];
            hairline(hdrBar, 0, 0, width);

            NSString *sideTitle = i ? L(@"修改后", @"After") : L(@"修改前", @"Before");
            BOOL needCheck = i && [rep[@"requires_page_check"] boolValue];
            NSColor *pillFg = needCheck ? aaAmber : (i ? arAccentBlue() : NSColor.secondaryLabelColor);
            NSColor *pillBg = needCheck ? [NSColor.systemOrangeColor colorWithAlphaComponent:0.14]
                                        : (i ? [arAccentBlue() colorWithAlphaComponent:0.12] : arSubtleSurface());
            CGFloat pw = arMeasurePillWidth(sideTitle, 52.0);
            pillBadge(hdrBar, sideTitle, NSMakeRect(10, 8, pw, 20), pillFg, pillBg);

            NSInteger curPg = [rep[i ? @"after_page" : @"page"] integerValue];
            NSInteger total = [rep[i ? @"page_count" : @"before_count"] integerValue];
            if (total > 1) {
                NSString *pgLabel = [NSString stringWithFormat:L(@"第 %ld / %ld 页", @"Page %ld / %ld"),
                                                               (long)curPg, (long)total];
                CGFloat btnW = MIN(width - pw - 28.0, MAX(104.0, ceil([pgLabel sizeWithAttributes:@{
                    NSFontAttributeName : [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium]
                }].width) + 32.0));
                ARActionButton *pick = actionBtn(hdrBar, pgLabel,
                                                 NSMakeRect(width - btnW - 10, 6, btnW, 24), self,
                                                 @selector(showProofPageMenu:), ARBtnSubtle,
                                                 @"chevron.up.chevron.down");
                pick.symbolTrailing = YES;
                pick.symbolPointSize = 9.0;
                pick.cornerRadius = 6.5;
                pick.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
                pick.tag = i;
                pick.toolTip = L(@"切换对照页码", @"Switch comparison page");
            } else {
                NSTextField *singleLbl = caption(hdrBar,
                    [NSString stringWithFormat:L(@"第 %ld 页", @"Page %ld"), (long)MAX(1, curPg)],
                    NSMakeRect(width - 96, 9, 86, 17), 11.5, NO);
                singleLbl.alignment = NSTextAlignmentRight;
            }

            NSScrollView *scroll = [[NSScrollView alloc] initWithFrame:NSMakeRect(10, 10, width - 20, stageH - hdrH - 20)];
            scroll.drawsBackground = NO;
            scroll.hasVerticalScroller = YES;
            scroll.hasHorizontalScroller = YES;
            scroll.autohidesScrollers = YES;
            scroll.scrollerStyle = NSScrollerStyleOverlay;
            NSImage *pgImg = i ? cmp.afterImage : cmp.beforeImage;
            ARPageImageView *image = [[ARPageImageView alloc] initWithFrame:scroll.bounds];
            image.image = pgImg;
            image.imageScaling = NSImageScaleProportionallyUpOrDown;
            image.accessibilityLabel = sideTitle;
            scroll.documentView = image;
            scroll.allowsMagnification = YES;
            scroll.minMagnification = 1;
            scroll.maxMagnification = 6;
            [views addObject:scroll];
            [pageCard addSubview:scroll];
        }
        // Synchronize zoom & scroll between left and right document pages
        for (NSUInteger i = 0; i < 2; i++) {
            NSScrollView *src = views[i];
            NSScrollView *dst = views[1 - i];
            src.contentView.postsBoundsChangedNotifications = YES;
            __weak NSScrollView *wSrc = src;
            __weak NSScrollView *wDst = dst;
            [NSNotificationCenter.defaultCenter addObserverForName:NSViewBoundsDidChangeNotification
                                                            object:src.contentView
                                                             queue:NSOperationQueue.mainQueue
                                                        usingBlock:^(NSNotification *n) {
                                                          Desk *s = weakSelf;
                                                          if (!s || s.verifyPageSyncing || !wSrc || !wDst) return;
                                                          s.verifyPageSyncing = YES;
                                                          if (fabs(wDst.magnification - wSrc.magnification) > 0.01)
                                                              wDst.magnification = wSrc.magnification;
                                                          [wDst.contentView scrollToPoint:wSrc.contentView.bounds.origin];
                                                          [wDst reflectScrolledClipView:wDst.contentView];
                                                          if (s.verifyZoomResetBtn) {
                                                              s.verifyZoomResetBtn.title = [NSString stringWithFormat:@"%ld%%", (long)llround(wSrc.magnification * 100.0)];
                                                              [s.verifyZoomResetBtn setNeedsDisplay:YES];
                                                          }
                                                          s.verifyPageSyncing = NO;
                                                        }];
        }
        self.verifyPages=views;
    } else [stageFrame addSubview:cmp];
    [bg addSubview:stageFrame];
    self.verifyCompareView = cmp;

    ARInputBox *rBox = [[ARInputBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    [bg addSubview:rBox];
    self.verifyRejectBox = rBox;
    NSTextField *rField = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 12, W - 64, 22)];
    rField.bordered = NO;
    rField.drawsBackground = NO;
    rField.focusRingType = NSFocusRingTypeNone;
    rField.font = [NSFont systemFontOfSize:13];
    rField.delegate = self;
    rField.placeholderString =
        L(@"画面变化由你确认。需重修时在此填写原因，回车提交…",
          @"Review the changes. Type a reason and press Return to request another fix…");
    [rBox addSubview:rField];
    self.verifyRejectField = rField;

    ARDynamicBox *vFoot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, 62)];
    vFoot.bgColor = arCardBg();
    [bg addSubview:vFoot];
    hairline(vFoot, 0, 61, W);

    if (pages) {
        // Compact Craft zoom HUD pill matching Compose (- 100% +)
        ARDynamicBox *zHud = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 16, 112, 30)];
        zHud.cornerRadius = 8.5;
        zHud.bgColor = arSubtleSurface();
        zHud.borderColor = arCardBorder();
        zHud.borderWidth = 0.85;
        zHud.blockWindowDrag = YES;
        [vFoot addSubview:zHud];
        ARActionButton *zOut = actionBtn(zHud, @"", NSMakeRect(3, 3, 28, 24), self,
                                         @selector(zoomDocumentProof:), ARBtnGhost, @"minus");
        zOut.tag = -1;
        zOut.cornerRadius = 6.0;
        zOut.symbolPointSize = 10.5;
        zOut.toolTip = L(@"同步缩小两侧页面", @"Zoom out both pages");
        ARActionButton *zFit = actionBtn(zHud, @"100%", NSMakeRect(33, 3, 46, 24), self,
                                         @selector(zoomDocumentProof:), ARBtnGhost, nil);
        zFit.tag = 0;
        zFit.cornerRadius = 6.0;
        zFit.font = [NSFont monospacedDigitSystemFontOfSize:11.0 weight:NSFontWeightMedium];
        zFit.toolTip = L(@"重置为整页适应", @"Reset to fit page");
        self.verifyZoomResetBtn = zFit;
        ARActionButton *zIn = actionBtn(zHud, @"", NSMakeRect(81, 3, 28, 24), self,
                                        @selector(zoomDocumentProof:), ARBtnGhost, @"plus");
        zIn.tag = 1;
        zIn.cornerRadius = 6.0;
        zIn.symbolPointSize = 10.5;
        zIn.toolTip = L(@"同步放大两侧页面", @"Zoom in both pages");
    } else {
        self.verifyZoomResetBtn = nil;
        actionBtn(vFoot, L(@"重新截取", @"Recapture"), NSMakeRect(20, 15, 98, 32), self,
                  @selector(recaptureVerify:), ARBtnSecondary, @"camera.viewfinder")
            .cornerRadius = 8.5;

        actionBtn(vFoot, L(@"重新框选", @"Reselect"), NSMakeRect(126, 15, 104, 32), self,
                  @selector(reframeVerify:), ARBtnSecondary, @"crop").cornerRadius=8.5;
    }
    CGFloat okW = inBatch ? 156 : 142;
    ARActionButton *okBtn =
        actionBtn(vFoot, inBatch ? L(@"通过并下一条", @"Accept & Next") : L(@"验收通过", @"Accept Fix"),
                  NSMakeRect(W - 20 - okW, 15, okW, 32), self,
                  @selector(acceptVerifyNow:), ARBtnPrimary, @"checkmark.circle.fill");
    okBtn.cornerRadius = 8.5;
    okBtn.keycapHint = @"⌘↩";
    okBtn.toolTip = inBatch ? L(@"通过当前批注并自动进入下一条 (⌘↩)", @"Approve this item and continue to the next (⌘↩)")
                            : L(@"标记当前修改已验收通过 (⌘↩)", @"Mark this fix as verified (⌘↩)");
    self.verifyAcceptBtn = okBtn;

    ARActionButton *rejBtn =
        actionBtn(vFoot, L(@"打回重修", @"Reject & Fix"), NSMakeRect(W - 20 - okW - 12 - 118, 15, 118, 32), self,
                  @selector(rejectVerifyNow:), ARBtnDanger, @"arrow.uturn.backward");
    rejBtn.cornerRadius = 8.5;
    self.verifyRejectBtn = rejBtn;

    [NSApp activateIgnoringOtherApps:YES];
    if (!wasVisible || fabs(prevSz.width - W) > 1 || fabs(prevSz.height - H) > 1)
        [self centerPanelOnActiveScreen:self.verifyPanel];
    [self.verifyPanel makeKeyAndOrderFront:nil];
    if (!pages) [self.verifyPanel makeFirstResponder:cmp];
    arHaptic(NSHapticFeedbackPatternGeneric);
}
