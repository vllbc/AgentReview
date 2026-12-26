// Recording composer and exact-export confirmation, included inside Desk.
- (NSDictionary *)confirmRecordingExport:(NSDictionary *)entry queue:(BOOL)queue {
    // Do the encode off the main thread. Cancellation leaves the draft editable.
    NSPanel *progPanel = [[NSPanel alloc]
        initWithContentRect:NSMakeRect(0, 0, 420, 168)
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView
                    backing:NSBackingStoreBuffered
                      defer:NO];
    progPanel.titleVisibility = NSWindowTitleHidden;
    progPanel.titlebarAppearsTransparent = YES;
    progPanel.movableByWindowBackground = YES;
    progPanel.level = MAX(NSFloatingWindowLevel, NSApp.keyWindow.level + 1);
    progPanel.hasShadow = YES;
    ARSheet *progRoot = [[ARSheet alloc] initWithFrame:NSMakeRect(0, 0, 420, 168)];
    progPanel.contentView = progRoot;
    iconBadge(progRoot, @"film.stack", arAccentBlue(), NSMakeRect(20, 22, 32, 32));
    caption(progRoot, L(@"正在本机导出录屏…", @"Exporting recording locally…"),
            NSMakeRect(62, 20, 338, 22), 15.5, YES);
    caption(progRoot, L(@"导出后可以先查看成片。", @"Review the final clip before continuing."),
            NSMakeRect(62, 43, 338, 17), 12.0, NO);
    NSProgressIndicator *spinner = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(20, 78, 380, 16)];
    spinner.indeterminate = YES;
    [spinner startAnimation:nil];
    [progRoot addSubview:spinner];
    ARDynamicBox *pFoot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 112, 420, 56)];
    pFoot.flippedCoords = YES;
    pFoot.bgColor = arCardBg();
    [progRoot addSubview:pFoot];
    hairline(pFoot, 0, 0, 420);
    CGFloat pBackW = arUseEnglish() ? 128.0 : 96.0;
    ARActionButton *pCancel = actionBtn(pFoot, L(@"返回编辑", @"Back to Editing"),
                                        NSMakeRect(420 - 20 - pBackW, 13, pBackW, 30), self,
                                        @selector(finishEvidence:), ARBtnSecondary, nil);
    pCancel.tag = NSModalResponseCancel;
    pCancel.keyEquivalent = @"\e";

    __block NSDictionary *result = nil;
    __block BOOL cancelled = NO;
    NSDictionary *snapshot = [entry copy];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSDictionary *reply = [self bridge:@{@"client":@"prepare_recording",@"entry":snapshot}];
        CFRunLoopPerformBlock(CFRunLoopGetMain(),
                              (__bridge CFArrayRef)@[NSModalPanelRunLoopMode, NSDefaultRunLoopMode], ^{
            if (cancelled) {
                if (reply[@"video_path"]) [self removeOwnedRecording:reply];
                return;
            }
            result = reply;
            if (NSApp.modalWindow == progPanel) [NSApp stopModalWithCode:NSModalResponseOK];
        });
        CFRunLoopWakeUp(CFRunLoopGetMain());
    });
    [self centerPanelOnActiveScreen:progPanel];
    [progPanel makeKeyAndOrderFront:nil];
    NSModalResponse progCode = [NSApp runModalForWindow:progPanel];
    [progPanel orderOut:nil];
    if (progCode != NSModalResponseOK) {
        cancelled = YES;
        if (result[@"video_path"]) [self removeOwnedRecording:result];
        return nil;
    }
    if (![result[@"prepared_digest"] length] || ![result[@"video_path"] length]) {
        alert(L(@"未导出录屏", @"Recording not exported"),
              result[@"error"] ?: L(@"请检查 FFmpeg 和磁盘空间，原片未发送。", @"Check FFmpeg and disk space. Original not sent."));
        return nil;
    }

    CGFloat PW = 564.0, PH = 436.0;
    NSPanel *prevPanel = [[NSPanel alloc]
        initWithContentRect:NSMakeRect(0, 0, PW, PH)
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView
                    backing:NSBackingStoreBuffered
                      defer:NO];
    prevPanel.titleVisibility = NSWindowTitleHidden;
    prevPanel.titlebarAppearsTransparent = YES;
    prevPanel.movableByWindowBackground = YES;
    prevPanel.level = MAX(NSFloatingWindowLevel, NSApp.keyWindow.level + 1);
    prevPanel.hasShadow = YES;
    ARSheet *prevRoot = [[ARSheet alloc] initWithFrame:NSMakeRect(0, 0, PW, PH)];
    prevPanel.contentView = prevRoot;
    iconBadge(prevRoot, @"checkmark.seal.fill", arAccentBlue(), NSMakeRect(20, 20, 32, 32));
    caption(prevRoot, L(@"确认这段录屏", @"Check the exported clip"),
            NSMakeRect(62, 18, PW - 82, 22), 16.0, YES);
    NSInteger expMasks = [result[@"masked_count"] integerValue];
    double expSec = [result[@"duration_ms"] doubleValue] / 1000.0;
    NSString *expMuted = [result[@"muted"] boolValue] ? L(@" · 已静音", @" · Muted") : @"";
    caption(prevRoot,
            arUseEnglish()
                ? [NSString stringWithFormat:@"%.1f s · %@%@ · Play through to verify masks",
                                             expSec, arPlural(expMasks, @"fixed mask", @"fixed masks"), expMuted]
                : [NSString stringWithFormat:@"成片 %.1f 秒 · 固定遮挡 %ld 处%@ · 请播放检查遮挡位置",
                                             expSec, (long)expMasks, expMuted],
            NSMakeRect(62, 42, PW - 82, 17), 12.0, NO);
    hairline(prevRoot, 0, 68, PW);

    ARDynamicBox *stage = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 80, PW - 40, 284)];
    stage.cornerRadius = 10.0;
    stage.bgColor = arStageBg();
    stage.borderColor = arCardBorder();
    stage.borderWidth = 1.0;
    stage.wantsLayer = YES;
    stage.layer.cornerRadius = 10.0;
    stage.layer.masksToBounds = YES;
    [prevRoot addSubview:stage];

    AVPlayerView *movie = [[AVPlayerView alloc] initWithFrame:NSInsetRect(stage.bounds, 4, 4)];
    movie.controlsStyle = AVPlayerViewControlsStyleInline;
    movie.showsFullScreenToggleButton = NO;
    movie.showsSharingServiceButton = NO;
    movie.wantsLayer = YES;
    movie.layer.cornerRadius = 7.0;
    movie.layer.masksToBounds = YES;
    movie.player = [AVPlayer playerWithURL:[NSURL fileURLWithPath:result[@"video_path"]]];
    [stage addSubview:movie];

    ARDynamicBox *cFoot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, PH - 58, PW, 58)];
    cFoot.flippedCoords = YES;
    cFoot.bgColor = arCardBg();
    [prevRoot addSubview:cFoot];
    hairline(cFoot, 0, 0, PW);

    CGFloat cBackW = arUseEnglish() ? 128.0 : 96.0;
    ARActionButton *backBtn = actionBtn(cFoot, L(@"返回编辑", @"Back to Editing"),
                                        NSMakeRect(20, 14, cBackW, 30), self, @selector(finishEvidence:),
                                        ARBtnSecondary, nil);
    backBtn.cornerRadius = 8.0;
    backBtn.tag = NSAlertSecondButtonReturn;
    backBtn.keyEquivalent = @"\e";

    NSString *okTitle = queue ? L(@"确认加入队列", @"Add to Queue")
                              : [self composeSendTitleForLinked:[entry[@"target"] length] > 0];
    ARActionButton *okBtn = actionBtn(cFoot, okTitle, NSMakeRect(PW - 166, 14, 146, 30), self,
                                      @selector(finishEvidence:), ARBtnPrimary,
                                      queue ? @"tray.and.arrow.down" : @"paperplane.fill");
    okBtn.tag = NSAlertFirstButtonReturn;
    okBtn.cornerRadius = 8.5;
    okBtn.keyEquivalent = @"\r";
    okBtn.keyEquivalentModifierMask = NSEventModifierFlagCommand;
    okBtn.keycapHint = @"⌘↩";

    [self centerPanelOnActiveScreen:prevPanel];
    [prevPanel makeKeyAndOrderFront:nil];
    NSModalResponse choice = [NSApp runModalForWindow:prevPanel];
    [prevPanel orderOut:nil];
    [movie.player pause];
    BOOL failed = movie.player.currentItem.status == AVPlayerItemStatusFailed;
    movie.player = nil;
    if (choice != NSAlertFirstButtonReturn || failed) {
        [self removeOwnedRecording:result];
        if (failed) alert(L(@"无法预览", @"Preview failed"),L(@"请重新导出录屏。", @"Export again before sending."));
        return nil;
    }
    return result;
}

- (void)toggleRecordingMute:(ARActionButton *)sender {
    sender.activeState = !sender.activeState;
    sender.btnStyle = sender.activeState ? ARBtnTint : ARBtnSubtle;
    sender.symbolName = sender.activeState ? @"speaker.slash.fill" : @"speaker.wave.2.fill";
    sender.title = sender.activeState ? L(@"已静音", @"Muted") : L(@"保留声音", @"Audio On");
    [sender setNeedsDisplay:YES];
    arHaptic(NSHapticFeedbackPatternAlignment);
}

- (void)seekRecording:(NSSlider *)slider {
    [self.previewPlayer pause];
    [self.previewPlayer seekToTime:CMTimeMakeWithSeconds(slider.doubleValue,600)
                  toleranceBefore:kCMTimeZero toleranceAfter:kCMTimeZero];
    self.previewPlayBtn.title = L(@"播放原片",@"Preview");
    ((ARActionButton *)self.previewPlayBtn).symbolName = @"play.fill";
    [self.previewPlayBtn setNeedsDisplay:YES];
}

- (void)insertVideoTime:(NSButton *)btn {
    double seconds = CMTimeGetSeconds(self.previewPlayer.currentTime);
    if (!isfinite(seconds) || seconds < 0) return;
    [self.previewPlayer pause];
    self.previewPlayBtn.title = L(@"播放原片", @"Preview");
    self.activeField.stringValue = [self.activeField.stringValue stringByAppendingFormat:L(@" [原片 %.1fs] ", @" [Original %.1fs] "), seconds];
    [self.activeField.window makeFirstResponder:self.activeField];
}
- (void)toggleVideoPreview:(NSButton *)btn {
    if (!self.previewPlayer)
        return;
    ARActionButton *ab = [btn isKindOfClass:ARActionButton.class] ? (ARActionButton *)btn : nil;
    if (self.previewPlayer.rate > 0.01) {
        [self.previewPlayer pause];
        btn.title = L(@"播放原片", @"Preview");
        if (ab)
            ab.symbolName = @"play.fill";
    } else {
        CMTime dur = self.previewPlayer.currentItem.duration;
        CMTime cur = self.previewPlayer.currentTime;
        if (CMTIME_IS_NUMERIC(dur) && CMTimeCompare(cur, CMTimeSubtract(dur, CMTimeMake(1, 10))) >= 0)
            [self.previewPlayer seekToTime:kCMTimeZero];
        self.previewThumbView.hidden = YES;
        [self.previewPlayer play];
        btn.title = L(@"暂停原片", @"Pause");
        if (ab)
            ab.symbolName = @"pause.fill";
    }
    [btn setNeedsDisplay:YES];
}

- (void)composeRecording:(NSImage *)thumb
              durationMs:(NSInteger)durMs
                    info:(NSMutableDictionary *)info {
    BOOL linked = [self currentDestination].length>0;
    info[@"target"] = [self currentDestination];
    NSDictionary *rctx = [self currentReviewContext];
    if (rctx) {
        info[@"review_context"] = rctx;
        info[@"receiver_label"] =
            [self.activeReview[@"agent_label"] length] ? self.activeReview[@"agent_label"]
                                                       : (self.label ?: L(@"手动复制", @"Copy"));
    } else {
        info[@"receiver_label"] = self.label ?: L(@"手动复制", @"Copy");
    }

    NSString *appName = info[@"application"] ?: @"";
    NSString *urlStr = info[@"url"] ?: @"";
    NSString *winTitle = info[@"window"] ?: @"";
    NSMutableArray *parts = [NSMutableArray array];
    if (appName.length)
        [parts addObject:appName];
    if (urlStr.length)
        [parts addObject:urlStr];
    else if (winTitle.length)
        [parts addObject:winTitle];
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : L(@"屏幕选区录屏", @"Screen Region Recording");

    CGFloat W = 580, H = 562;
    ComposePanel *panel =
        [[ComposePanel alloc] initWithContentRect:NSMakeRect(0, 0, W, H)
                                        styleMask:NSWindowStyleMaskTitled |
                                                  NSWindowStyleMaskFullSizeContentView
                                          backing:NSBackingStoreBuffered
                                            defer:NO];
    panel.titleVisibility = NSWindowTitleHidden;
    panel.titlebarAppearsTransparent = YES;
    panel.movableByWindowBackground = YES;
    panel.level = NSFloatingWindowLevel;
    panel.hasShadow = YES;

    ARDynamicBox *bg = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, H)];
    bg.bgColor = arCanvasBg();
    panel.contentView = bg;

    iconBadge(bg, @"video.fill", NSColor.systemRedColor, NSMakeRect(20, H - 52, 30, 30));

    NSTextField *titleLabel = [NSTextField
        labelWithString:[NSString stringWithFormat:L(@"录屏已完成 · %@", @"Recording Ready · %@"),
                                                   formatDurationSec(MAX(1, (durMs + 500) / 1000))]];
    titleLabel.frame = NSMakeRect(58, H - 40, 240, 20);
    titleLabel.font = [NSFont systemFontOfSize:15.5 weight:NSFontWeightBold];
    titleLabel.textColor = NSColor.labelColor;
    [bg addSubview:titleLabel];

    NSString *agentTag =
        linked ? [NSString stringWithFormat:@"● %@", self.label.length ? self.label : @"T3"]
               : L(@"手动复制", @"Copy MD");
    NSFont *badgeFont = [NSFont systemFontOfSize:11.5 weight:NSFontWeightSemibold];
    CGFloat bw = MIN(200, MAX(84, ceil([agentTag sizeWithAttributes:@{NSFontAttributeName : badgeFont}].width) + 34));
    ARActionButton *recSwitch =
        actionBtn(bg, agentTag, NSMakeRect(W - bw - 20, H - 48, bw, 24), self,
                  @selector(showComposeReceiverMenu:), linked ? ARBtnTint : ARBtnSubtle,
                  @"chevron.down");
    recSwitch.cornerRadius = 12;
    recSwitch.font = badgeFont;
    recSwitch.symbolTrailing = YES;
    recSwitch.symbolPointSize = 9.5;
    recSwitch.toolTip = L(@"点击 1 秒切换接收 Agent 或会话", @"Click to switch receiver agent/chat");
    self.composeReceiverBtn = recSwitch;
    self.composeActiveInfo = info;
    self.composePanelWidth = W;

    NSTextField *subLabel = [NSTextField labelWithString:contextLine];
    subLabel.frame = NSMakeRect(58, H - 56, MAX(80, recSwitch.frame.origin.x - 68), 15);
    subLabel.font = [NSFont systemFontOfSize:11.5];
    subLabel.textColor = NSColor.secondaryLabelColor;
    subLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:subLabel];
    self.composeSubLabel = subLabel;

    ARDynamicBox *previewFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 254, W - 40, H - 320)];
    previewFrame.wantsLayer = YES;
    previewFrame.layer.cornerRadius = 12;
    previewFrame.borderWidth = 1.0;
    previewFrame.borderColor = arCardBorder();
    previewFrame.bgColor = arStageBg();
    previewFrame.layer.masksToBounds = YES;
    NSImageView *preview = nil;
    if (thumb) {
        preview = [NSImageView imageViewWithImage:thumb];
        preview.frame = previewFrame.bounds;
        preview.imageScaling = NSImageScaleProportionallyUpOrDown;
        [previewFrame addSubview:preview];
    }
    self.previewThumbView = preview;
    NSString *videoPath = info[@"video_path"];
    ARRegions *overlay = [[ARRegions alloc] initWithFrame:previewFrame.bounds];
    overlay.mediaSize = thumb.size;
    overlay.identifier = @"recordingRegions";
    overlay.toolTip = L(@"拖动或点两个角遮挡整段录屏。可重复添加。",@"Drag or click two corners to mask this area for the entire clip.");
    id endObs = nil, timeObs = nil;

    double totalSec = MAX(0.5, durMs / 1000.0);
    __block double trimStartVal = 0.0, trimEndVal = 0.0;
    ARTimelineScrubber *scrubber = [[ARTimelineScrubber alloc] initWithFrame:NSMakeRect(12, 198, W - 24, 48)];
    scrubber.duration = totalSec;
    scrubber.trimStart = 0.0;
    scrubber.trimEnd = totalSec;
    scrubber.currentTime = 0.0;
    scrubber.accessibilityLabel = L(@"预览原片进度与裁剪轨道", @"Original recording timeline and trim scrubber");
    __weak Desk *weakSelf = self;
    scrubber.onSeek = ^(double sec) {
        Desk *s = weakSelf;
        if (!s.previewPlayer) return;
        [s.previewPlayer pause];
        [s.previewPlayer seekToTime:CMTimeMakeWithSeconds(sec, 600)
                    toleranceBefore:kCMTimeZero toleranceAfter:kCMTimeZero];
        s.previewPlayBtn.title = L(@"播放原片", @"Preview");
        if ([s.previewPlayBtn isKindOfClass:ARActionButton.class])
            ((ARActionButton *)s.previewPlayBtn).symbolName = @"play.fill";
        [s.previewPlayBtn setNeedsDisplay:YES];
    };
    scrubber.onTrimChange = ^(double sVal, double eVal) {
        trimStartVal = sVal;
        trimEndVal = eVal;
    };
    [bg addSubview:scrubber];

    if (videoPath.length && [NSFileManager.defaultManager isReadableFileAtPath:videoPath]) {
        AVPlayer *player = [AVPlayer playerWithURL:[NSURL fileURLWithPath:videoPath]];
        player.muted = YES;
        AVPlayerLayer *playerLayer = [AVPlayerLayer playerLayerWithPlayer:player];
        playerLayer.videoGravity = AVLayerVideoGravityResizeAspect;
        NSView *videoHost = [[NSView alloc] initWithFrame:previewFrame.bounds];
        videoHost.layer = playerLayer;
        videoHost.wantsLayer = YES;
        [previewFrame addSubview:videoHost positioned:NSWindowAbove relativeTo:preview];
        self.previewPlayer = player;
        overlay.playerLayer = playerLayer;
        __weak ARTimelineScrubber *weakScrub = scrubber;
        timeObs = [player addPeriodicTimeObserverForInterval:CMTimeMake(1,10) queue:dispatch_get_main_queue() usingBlock:^(CMTime time) {
            if (CMTIME_IS_NUMERIC(time) && weakScrub && weakScrub.dragMode == 0)
                weakScrub.currentTime = CMTimeGetSeconds(time);
        }];

        ARActionButton *playBtn =
            actionBtn(bg, L(@"播放原片", @"Preview"), NSMakeRect(20, 132, 98, 28), self,
                      @selector(toggleVideoPreview:), ARBtnSecondary, @"play.fill");
        playBtn.cornerRadius = 8.0;
        playBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        self.previewPlayBtn = playBtn;

        endObs = [NSNotificationCenter.defaultCenter
            addObserverForName:AVPlayerItemDidPlayToEndTimeNotification
                        object:player.currentItem
                         queue:NSOperationQueue.mainQueue
                    usingBlock:^(NSNotification *note) {
                      [weakSelf.previewPlayer seekToTime:kCMTimeZero];
                      weakSelf.previewPlayBtn.title = L(@"播放原片", @"Preview");
                      if ([weakSelf.previewPlayBtn isKindOfClass:ARActionButton.class])
                          ((ARActionButton *)weakSelf.previewPlayBtn).symbolName = @"play.fill";
                      [weakSelf.previewPlayBtn setNeedsDisplay:YES];
                    }];
    }
    [previewFrame addSubview:overlay];
    [bg addSubview:previewFrame];

    // Mask status row + unified pill toolbar
    NSTextField *maskHint = [NSTextField labelWithString:
        L(@"在画面中拖框或点两角，可遮挡整段录屏的固定区域", @"Drag or click two corners on the video to mask a fixed area.")];
    maskHint.font = [NSFont systemFontOfSize:11.5];
    maskHint.textColor = NSColor.secondaryLabelColor;
    maskHint.frame = NSMakeRect(21, 171, W - 150, 17);
    maskHint.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:maskHint];

    ARActionButton *undo = actionBtn(bg, L(@"撤销遮挡", @"Undo Mask"), NSMakeRect(W - 122, 166, 102, 26),
                                     overlay, @selector(undoRegion:), ARBtnSubtle, @"arrow.uturn.backward");
    undo.cornerRadius = 7.5;
    undo.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    undo.enabled = NO;

    __weak ARRegions *weakRegions = overlay;
    __weak ARActionButton *weakUndo = undo;
    __weak NSTextField *weakHint = maskHint;
    __weak NSTextField *weakContext = subLabel;
    overlay.onChange = ^{
        ARRegions *view = weakRegions;
        weakUndo.enabled = view.selecting || view.regions.count;
        [weakUndo setNeedsDisplay:YES];
        weakContext.stringValue = view.regions.count ?
             L(@"已隐藏窗口标题、网址及附加信息", @"Window, URL and extra context removed") : contextLine;
        weakHint.stringValue = view.selecting ? L(@"请选择另一个角，Esc 取消当前框", @"Select the other corner. Esc cancels this mask.")
            : view.regions.count ? (arUseEnglish()
                ? [NSString stringWithFormat:@"%ld fixed %@ · Check moving content after export.",
                                             (long)view.regions.count, view.regions.count == 1 ? @"mask" : @"masks"]
                : [NSString stringWithFormat:@"已加 %ld 处固定遮挡 · 导出后请检查移动内容", (long)view.regions.count])
            : L(@"在画面中拖框或点两角，可遮挡整段录屏的固定区域", @"Drag or click two corners on the video to mask a fixed area.");
    };
    panel.onCancelOverride = ^BOOL{
        if (!weakRegions.selecting) return NO;
        [weakRegions undoRegion:nil];
        return YES;
    };
    panel.onUndoMarkup = ^BOOL{
        if (weakRegions.window.firstResponder != weakRegions) return NO;
        [weakRegions undoRegion:nil];
        return YES;
    };

    ARActionButton *muteBtn = actionBtn(bg, L(@"保留声音", @"Audio On"),
                                        NSMakeRect(126, 132, 98, 28), self,
                                        @selector(toggleRecordingMute:), ARBtnSubtle, @"speaker.wave.2.fill");
    muteBtn.cornerRadius = 8.0;
    muteBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    muteBtn.toolTip = L(@"点击切换导出时是否静音", @"Toggle whether exported clip is muted");

    ARActionButton *stamp = actionBtn(bg, L(@"标记时间", @"Timestamp"),
                                      NSMakeRect(W - 122, 132, 102, 28), self,
                                      @selector(insertVideoTime:), ARBtnSubtle, @"clock");
    stamp.cornerRadius = 8.0;
    stamp.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
    stamp.enabled = self.previewPlayer != nil;

    ARInputBox *fieldBox = [[ARInputBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    [bg addSubview:fieldBox];
    self.recordingFieldBox = fieldBox;

    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(12, 12, W - 64, 22)];
    field.bordered = NO;
    field.drawsBackground = NO;
    field.focusRingType = NSFocusRingTypeNone;
    field.font = [NSFont systemFontOfSize:13.5];
    field.placeholderString =
        L(@"补充一句修改说明（可选），回车直接发给 AI…",
          @"Add a short note (optional), press Return to send…");
    field.delegate = self;
    [fieldBox addSubview:field];
    self.activeField = field;

    ARDynamicBox *recFooter = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, 0, W, 60)];
    recFooter.bgColor = arCardBg();
    [bg addSubview:recFooter];
    hairline(recFooter, 0, 59, W);

    NSString *sendTitle = [self composeSendTitleForLinked:linked];
    ARActionButton *sendBtn =
        actionBtn(recFooter, sendTitle, NSMakeRect(W - 156, 14, 136, 32), self,
                  @selector(submitComposer:), ARBtnPrimary, @"paperplane.fill");
    sendBtn.cornerRadius = 8.5;
    sendBtn.keycapHint = @"⌘↩";
    sendBtn.toolTip=L(@"⌘↩ 发送，⌥↩ 加入队列",@"⌘↩ Send, ⌥↩ Queue");
    self.composeSendBtn = sendBtn;

    ARActionButton *queueBtn =
        actionBtn(recFooter, L(@"加入队列", @"Queue"), NSMakeRect(W - 282, 14, 118, 32),
                  self, @selector(queueComposer:), ARBtnSecondary, @"tray.and.arrow.down");
    queueBtn.cornerRadius = 8.5;
    queueBtn.keycapHint = @"⌥↩";
    self.composeQueueBtn = queueBtn;
    self.composeMdBtn = nil;
    [self reflowComposeFooterForLinked:linked];

    ARActionButton *cancelBtn =
        actionBtn(recFooter, L(@"丢弃", @"Discard"), NSMakeRect(20, 14, 72, 32), self,
                  @selector(cancelComposer:), ARBtnSecondary, nil);
    cancelBtn.cornerRadius = 8.5;
    cancelBtn.toolTip=L(@"丢弃原始录屏",@"Discard original recording");

    panel.initialFirstResponder = field;
    [self centerPanelOnActiveScreen:panel];
    [panel makeKeyAndOrderFront:nil];
    [panel makeFirstResponder:field];

    NSModalResponse code;
    NSDictionary *confirmed = nil;
    while (YES) {
        code = [NSApp runModalForWindow:panel];
        if (code == NSAlertSecondButtonReturn) break;
        if (self.binding) { NSBeep(); continue; }
        if (field.stringValue.length>4000) {
            alert(L(@"录屏批注过长",@"Note too long"),L(@"最多输入 4000 字。",@"Enter at most 4000 characters."));
            continue;
        }
        if (![self reviewNoteForSecrets]) continue;
        if (overlay.selecting) {
            NSBeep();
            [panel makeFirstResponder:overlay];
            continue;
        }
        double start = trimStartVal, end = trimEndVal;
        info[@"trim_start"] = @(start); info[@"trim_end"] = @(end);
        info[@"mute"] = @(muteBtn.activeState);
        if (overlay.regions.count) info[@"masks"] = [overlay.regions copy];
        else [info removeObjectForKey:@"masks"];
        if (start || end || [info[@"mute"] boolValue] || overlay.regions.count || [info[@"minimal"] boolValue]) {
            [self.previewPlayer pause];
            [panel orderOut:nil];
            confirmed = [self confirmRecordingExport:info queue:code==NSAlertThirdButtonReturn];
            if (!confirmed) {
                [panel makeKeyAndOrderFront:nil];
                continue;
            }
        }
        info[@"safe_queue"] = @YES;
        break;
    }
    if (timeObs) [self.previewPlayer removeTimeObserver:timeObs];
    if (endObs)
        [NSNotificationCenter.defaultCenter removeObserver:endObs];
    [self.previewPlayer pause];
    self.previewPlayer = nil;
    self.previewPlayBtn = nil;
    self.previewThumbView = nil;
    self.recordingFieldBox = nil;
    self.composeActiveInfo=nil;
    self.activeField=nil;
    [panel orderOut:nil];
    if (code == NSAlertSecondButtonReturn) {
        [self removeOwnedRecording:info];
        return;
    }
    if (confirmed) {
        [self removeOwnedRecording:info];
        [info removeObjectsForKeys:@[@"trim_start",@"trim_end",@"mute",@"masks"]];
        [info addEntriesFromDictionary:confirmed];
        if ([info[@"minimal"] boolValue]) {
            [info removeObjectsForKeys:@[@"element",@"element_label",@"window",@"url",@"document",@"ocr_text",@"source_candidates",@"source_project",@"cursor_hex"]];
        } else [info removeObjectForKey:@"minimal"];
    }
    info[@"text"] = [field.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (code == NSAlertThirdButtonReturn) {
        [self.queue addObject:info];
        [self saveQueueToDisk];
        [self updateBadgeTitle];
        if (self.queueWindow.isVisible)
            [self redrawQueueWindow];
        return;
    }
    NSMutableArray *batch = [[self matchingQueue:NO] mutableCopy];
    [batch addObject:info];
    [self.queueWindow orderOut:nil];
    [self dispatchItems:batch];
}
