// Keep the app, window, comment and report together across asynchronous capture.
- (void)finishVerification:(NSString *)error {
    if (error.length && self.pendingVerifyInfo) self.verifyUnavailable = YES;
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
    NSDictionary *autoRep = self.pendingVerifyInfo[@"auto_report"];
    if ([autoRep isKindOfClass:NSDictionary.class] && [autoRep[@"ok"] boolValue]) {
        [self showVerifyModalForReport:autoRep];
        return;
    }
    [self beginVerification:self.pendingVerifyInfo reframe:NO];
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
        if ([anchor[@"comment_id"] isEqual:self.pendingVerifyInfo[@"comment_id"]])
            self.verifyUnavailable = YES;
        NSAlert *pause=[NSAlert new];
        pause.messageText=L(@"请重新定位原来的选区", @"Locate the original area again");
        pause.informativeText=L(@"无法确认原窗口、位置或显示比例。请检查页面和遮挡，框选后会先预览。", @"The window, position or scale could not be confirmed. Check the page and select again for a preview.");
        [pause addButtonWithTitle:L(@"重新框选", @"Select area")];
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
        NSAlert *a=[NSAlert new];
        a.messageText=L(@"确认验收画面", @"Check the comparison image");
        a.informativeText=masks.count ? L(@"遮挡沿用原来的相对位置。请确认敏感内容全部被覆盖后再保存。", @"Masks use the original relative positions. Check that private content is covered before saving.") :
            L(@"请确认这是原来的选区。确认后只在本机比较。", @"Check the original area. Comparison runs locally.");
        NSImageView *view=[[NSImageView alloc] initWithFrame:NSMakeRect(0,0,540,320)];
        view.image=image;
        view.imageScaling=NSImageScaleProportionallyUpOrDown;
        a.accessoryView=view;
        [a addButtonWithTitle:L(@"取消", @"Cancel")];
        [a addButtonWithTitle:L(@"保存并比较", @"Save and compare")];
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
        if ([self.pendingVerifyInfo[@"comment_id"] isEqual:anchor[@"comment_id"]]) {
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
    NSAlert *editor=[NSAlert new];
    editor.messageText=L(@"忽略动态区域", @"Ignore dynamic areas");
    editor.informativeText=L(@"拖动或点两个角，排除计时器等变化。这里只影响比较，不会遮住截图内容。", @"Drag or click two corners to exclude areas such as timers. This changes the comparison only. The screenshot stays visible.");
    NSView *container=[[NSView alloc] initWithFrame:NSMakeRect(0,0,540,344)];
    NSImageView *view=[[NSImageView alloc] initWithFrame:NSMakeRect(0,40,540,304)];
    view.image=image;
    view.imageScaling=NSImageScaleProportionallyUpOrDown;
    [container addSubview:view];
    ARRegions *overlay=[[ARRegions alloc] initWithFrame:view.frame];
    overlay.diffMode=YES;
    overlay.mediaSize=image.size;
    [overlay.regions addObjectsFromArray:report[@"ignore_regions"] ?: @[]];
    [container addSubview:overlay];
    NSTextField *hint=[NSTextField labelWithString:@""];
    hint.frame=NSMakeRect(0,8,408,20);
    hint.textColor=NSColor.secondaryLabelColor;
    [container addSubview:hint];
    ARActionButton *undo=actionBtn(container,L(@"撤销", @"Undo"),NSMakeRect(444,6,94,28),overlay,@selector(undoRegion:),ARBtnSecondary,@"arrow.uturn.backward");
    editor.accessoryView=container;
    NSButton *apply=[editor addButtonWithTitle:L(@"重新比较", @"Compare again")];
    [editor addButtonWithTitle:L(@"取消", @"Cancel")];
    __weak ARRegions *weakOverlay=overlay;
    overlay.onChange=^{
        ARRegions *o=weakOverlay;
        hint.stringValue=o.selecting ? L(@"请选择另一个角", @"Select the other corner") :
            [NSString stringWithFormat:L(@"已忽略 %ld 处 · 方向键移动，空格选角", @"%ld excluded · Arrows to move, Space to set a corner"),(long)o.regions.count];
        undo.enabled=o.selecting || o.regions.count;
        apply.enabled=!o.selecting;
    };
    [overlay invalidateRegions];
    editor.window.initialFirstResponder=overlay;
    NSModalResponse answer=[editor runModal];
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

- (void)toggleVerifyDiff:(ARActionButton *)sender {
    if (!self.verifyCompareView)
        return;
    self.verifyCompareView.showDiff = !self.verifyCompareView.showDiff;
    sender.activeState = self.verifyCompareView.showDiff;
    [sender setNeedsDisplay:YES];
    [self.verifyCompareView setNeedsDisplay:YES];
    [self.verifyCompareView.window invalidateCursorRectsForView:self.verifyCompareView];
    arHaptic(NSHapticFeedbackPatternAlignment);
}

- (void)acceptVerifyNow:(id)sender {
    if (self.verifying) return;
    NSDictionary *report=self.verifyReport;
    NSString *version=report[@"report_id"] ?: @"";
    NSString *cid = self.verifyReport[@"comment_id"] ?: @"";
    NSString *rid = self.verifyReport[@"id"] ?: @"";
    [self.verifyPanel orderOut:nil];
    if (!rid.length)
        return;
    if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        [self syncFloatingDock];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *result = [self bridge:@{@"client" : @"accept_verify", @"id" : rid, @"comment_id":cid, @"report_id":version}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (![result[@"ok"] boolValue]) {
            if (version.length && self.verifyReport==report) [self.verifyPanel makeKeyAndOrderFront:nil];
            alert(L(@"验收未保存", @"Decision not saved"),result[@"error"] ?: @""); return;
        }
        if ([result[@"ok"] boolValue]) {
            self.hasUnverifiedDesktopBatch = YES;
            self.lastNotifiedVerifyId = nil;
            [self ensureVerifyPollTimer];
        }
        [self flashDockToast:L(@"✓ 视觉验收通过", @"✓ Visual Fix Verified")];
        if (self.showingHistory)
            [self showHistory:nil];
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
    [self.verifyPanel orderOut:nil];
    if (!rid.length)
        return;
    if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
        self.pendingVerifyInfo = nil;
        [self layoutFloatingDock];
        [self syncFloatingDock];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *rep = [self bridge:@{
          @"client" : @"reject_verify", @"comment_id":cid, @"report_id":version,
          @"id" : rid,
          @"reason" : reason,
          @"target" : tgt
      }];
      dispatch_async(dispatch_get_main_queue(), ^{
        NSString *delivery = rep[@"delivery"] ?: @"";
        BOOL sentToAgent = [delivery isEqual:@"sent"] || [delivery isEqual:@"launched"];
        if (rep[@"markdown"] || rep[@"message"]) {
            self.lastSentMarkdown = rep[@"markdown"] ?: rep[@"message"];
            [self updateLabel];
        }
        if ([rep[@"ok"] boolValue] && sentToAgent) {
            self.lastNotifiedVerifyId = nil;
            self.hasUnverifiedDesktopBatch = YES;
            [self ensureVerifyPollTimer];
            [self flashDockToast:L(@"↺ 已打回让 AI 重修", @"↺ Sent Diff Back to AI")];
        } else if ([rep[@"ok"] boolValue]) {
            NSString *clip = rep[@"markdown"] ?: rep[@"message"] ?: @"";
            if (clip.length) {
                [NSPasteboard.generalPasteboard clearContents];
                [NSPasteboard.generalPasteboard setString:clip forType:NSPasteboardTypeString];
            }
            [self flashDockToast:L(@"✓ 已复制重修说明 MD", @"✓ Copied Reject MD")];
        } else {
            if (!rep[@"id"] && self.verifyReport==report) [self.verifyPanel makeKeyAndOrderFront:nil];
            alert(L(@"打回重修未送达", @"Reject delivery failed"),
                  rep[@"delivery_error"] ?: rep[@"error"] ?: L(@"请检查目标会话", @"Check the target conversation"));
        }
        if (self.showingHistory)
            [self showHistory:nil];
      });
    });
}

- (void)showVerifyModalForReport:(NSDictionary *)rep {
    self.verifyReport = rep;
    CGFloat W = 660, H = 580;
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
    NSTextField *sLbl = [NSTextField labelWithString:sumText];
    sLbl.toolTip = sLbl.stringValue;
    sLbl.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    sLbl.textColor = vTint;
    sLbl.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:sLbl];

    ARActionButton *diffBtn =
        actionBtn(bg, L(@"Diff 热图", @"Diff Map"), NSMakeRect(W - 118, H - 63, 98, 28), self,
                  @selector(toggleVerifyDiff:), ARBtnSecondary, @"square.on.square.dashed");
    diffBtn.cornerRadius = 8;
    self.verifyDiffBtn = diffBtn;

    NSUInteger ignored=[rep[@"ignore_regions"] count];
    NSString *ignoreTitle=ignored ? [NSString stringWithFormat:L(@"已忽略 %lu 处", @"Ignoring %lu"),(unsigned long)ignored] :
        L(@"忽略动态区域", @"Ignore areas");
    ARActionButton *ignore=actionBtn(bg,ignoreTitle,NSMakeRect(W-262,H-63,136,28),self,
        @selector(ignoreVerificationRegions:),ARBtnSecondary,@"rectangle.dashed");
    ignore.enabled=[rep[@"report_id"] length]>0;
    ignore.toolTip=L(@"只影响差异计算，截图内容仍可见", @"Only affects the comparison. The screenshot remains visible.");
    sLbl.frame=NSMakeRect(58,H-72,W-325,16);
    NSString *original=rep[@"note"] ?: @"";
    ARDynamicBox *quoteBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, H - 110, W - 40, 30)];
    quoteBar.cornerRadius = 8.0;
    quoteBar.bgColor = arSubtleSurface();
    quoteBar.borderColor = arCardBorder();
    quoteBar.borderWidth = 0.85;
    [bg addSubview:quoteBar];
    if (original.length) {
        NSString *badgeTxt = L(@"原批注", @"Request");
        CGFloat bw = arUseEnglish() ? 60.0 : 48.0;
        pillBadge(quoteBar, badgeTxt, NSMakeRect(8, 5, bw, 20),
                  arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.12]);
        NSTextField *note = [NSTextField labelWithString:original];
        note.frame = NSMakeRect(14 + bw, 6, W - 64 - bw, 18);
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
        note.frame = NSMakeRect(10, 6, W - 60, 18);
        note.font = [NSFont systemFontOfSize:12.0 weight:NSFontWeightRegular];
        note.textColor = NSColor.secondaryLabelColor;
        note.lineBreakMode = NSLineBreakByTruncatingTail;
        note.maximumNumberOfLines = 1;
        [quoteBar addSubview:note];
    }
    ARDynamicBox *stageFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 134, W - 40, 320)];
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
    [stageFrame addSubview:cmp];
    [bg addSubview:stageFrame];
    self.verifyCompareView = cmp;

    ARDynamicBox *rBox = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    rBox.cornerRadius = 10;
    rBox.borderWidth = 1.0;
    rBox.borderColor = arCardBorder();
    rBox.bgColor = arCardBg();
    [bg addSubview:rBox];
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

    actionBtn(vFoot, L(@"重新截取", @"Recapture"), NSMakeRect(20, 15, 98, 32), self,
              @selector(recaptureVerify:), ARBtnSecondary, @"camera.viewfinder")
        .cornerRadius = 8.5;

    actionBtn(vFoot, L(@"重新框选", @"Reselect"), NSMakeRect(126, 15, 104, 32), self,
              @selector(reframeVerify:), ARBtnSecondary, @"crop").cornerRadius=8.5;
    ARActionButton *okBtn =
        actionBtn(vFoot, L(@"验收通过", @"Accept Fix"), NSMakeRect(W - 134, 15, 114, 32), self,
                  @selector(acceptVerifyNow:), ARBtnPrimary, @"checkmark.circle.fill");
    okBtn.cornerRadius = 8.5;

    ARActionButton *rejBtn =
        actionBtn(vFoot, L(@"打回重修", @"Reject & Fix"), NSMakeRect(W - 260, 15, 118, 32), self,
                  @selector(rejectVerifyNow:), ARBtnDanger, @"arrow.uturn.backward");
    rejBtn.cornerRadius = 8.5;

    [NSApp activateIgnoringOtherApps:YES];
    [self centerPanelOnActiveScreen:self.verifyPanel];
    [self.verifyPanel makeKeyAndOrderFront:nil];
    [self.verifyPanel makeFirstResponder:cmp];
    arHaptic(NSHapticFeedbackPatternGeneric);
}

