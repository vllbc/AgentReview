// Recording composer and exact-export confirmation, included inside Desk.
- (NSDictionary *)confirmRecordingExport:(NSDictionary *)entry queue:(BOOL)queue {
    // Do the encode off the main thread. Cancellation leaves the draft editable.
    NSAlert *progress = [NSAlert new];
    progress.messageText = L(@"正在本机导出录屏…", @"Exporting recording locally…");
    progress.informativeText = L(@"导出后可以先查看成片。", @"Review the final clip before continuing.");
    NSProgressIndicator *spinner = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(0,0,320,16)];
    spinner.indeterminate = YES;
    [spinner startAnimation:nil];
    progress.accessoryView = spinner;
    [progress addButtonWithTitle:L(@"返回编辑", @"Back to editing")];
    __block NSDictionary *result = nil;
    __block BOOL cancelled = NO;
    NSDictionary *snapshot = [entry copy];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSDictionary *reply = [self bridge:@{@"client":@"prepare_recording",@"entry":snapshot}];
        // This editor can itself be entered from a main dispatch callback.
        // AppKit's nested modal loop does not drain that same dispatch queue.
        CFRunLoopPerformBlock(CFRunLoopGetMain(),
                              (__bridge CFArrayRef)@[NSModalPanelRunLoopMode, NSDefaultRunLoopMode], ^{
            if (cancelled) {
                if (reply[@"video_path"]) [self removeOwnedRecording:reply];
                return;
            }
            result = reply;
            if (NSApp.modalWindow == progress.window) [NSApp stopModalWithCode:NSModalResponseOK];
        });
        CFRunLoopWakeUp(CFRunLoopGetMain());
    });
    if ([progress runModal] != NSModalResponseOK) {
        cancelled = YES;
        if (result[@"video_path"]) [self removeOwnedRecording:result];
        return nil;
    }
    if (![result[@"prepared_digest"] length] || ![result[@"video_path"] length]) {
        alert(L(@"未导出录屏", @"Recording not exported"),
              result[@"error"] ?: L(@"请检查 FFmpeg 和磁盘空间，原片未发送。", @"Check FFmpeg and disk space. Original not sent."));
        return nil;
    }
    NSAlert *preview = [NSAlert new];
    preview.messageText = L(@"确认这段录屏", @"Check the exported clip");
    preview.informativeText = [NSString stringWithFormat:
        L(@"成片 %.1f 秒 · 固定遮挡 %ld 处%@。请播放检查，遮挡不会跟随移动的内容。",
          @"%.1f seconds · %ld fixed masks%@. Play through to check. Masks don't follow moving content."),
        [result[@"duration_ms"] doubleValue]/1000.0,(long)[result[@"masked_count"] integerValue],
        [result[@"muted"] boolValue] ? L(@" · 已静音", @" · Muted") : @""];
    AVPlayerView *movie = [[AVPlayerView alloc] initWithFrame:NSMakeRect(0,0,490,276)];
    movie.controlsStyle = AVPlayerViewControlsStyleInline;
    movie.showsFullScreenToggleButton = NO;
    movie.showsSharingServiceButton = NO;
    movie.player = [AVPlayer playerWithURL:[NSURL fileURLWithPath:result[@"video_path"]]];
    preview.accessoryView = movie;
    [preview addButtonWithTitle:queue ? L(@"确认加入队列", @"Add to Queue") :
                    [self composeSendTitleForLinked:[entry[@"target"] length] > 0]];
    [preview addButtonWithTitle:L(@"返回编辑", @"Back to editing")];
    NSModalResponse choice = [preview runModal];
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
    NSString *contextLine = parts.count ? [parts componentsJoinedByString:@" · "] : @"屏幕选区录屏";

    CGFloat W = 564, H = 534;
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

    ARDynamicBox *previewFrame = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 232, W - 40, H - 298)];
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
    NSSlider *scrub = [NSSlider sliderWithValue:0 minValue:0 maxValue:MAX(.5,durMs/1000.0)
                                      target:self action:@selector(seekRecording:)];
    scrub.frame = NSMakeRect(18,203,W-36,22);
    scrub.continuous = YES;
    scrub.accessibilityLabel=L(@"预览原片进度",@"Original recording position");
    [bg addSubview:scrub];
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
        __weak NSSlider *weakSlider = scrub;
        timeObs = [player addPeriodicTimeObserverForInterval:CMTimeMake(1,10) queue:dispatch_get_main_queue() usingBlock:^(CMTime time) {
            if (CMTIME_IS_NUMERIC(time) && !weakSlider.cell.isHighlighted)
                weakSlider.doubleValue = CMTimeGetSeconds(time);
        }];

        ARActionButton *playBtn =
            actionBtn(bg, L(@"播放原片", @"Preview"), NSMakeRect(20, 130, 96, 26), self,
                      @selector(toggleVideoPreview:), ARBtnSecondary, @"play.fill");
        playBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        self.previewPlayBtn = playBtn;

        __weak Desk *weakSelf = self;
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
    ARActionButton *undo = actionBtn(bg, L(@"撤销遮挡",@"Undo mask"),NSMakeRect(W-132,170,112,26),overlay,
                                      @selector(undoRegion:),ARBtnSecondary,@"arrow.uturn.backward");
    undo.enabled = NO;
    NSTextField *maskHint = [NSTextField labelWithString:
        L(@"拖框或点两个角，遮挡整段录屏的固定位置", @"Drag or click two corners to mask an area throughout.")];
    maskHint.font = [NSFont systemFontOfSize:12];
    maskHint.textColor = NSColor.secondaryLabelColor;
    maskHint.frame = NSMakeRect(21,174,W-160,17);
    maskHint.lineBreakMode = NSLineBreakByTruncatingTail;
    [bg addSubview:maskHint];
    __weak ARRegions *weakRegions = overlay;
    __weak ARActionButton *weakUndo = undo;
    __weak NSTextField *weakHint = maskHint;
    __weak NSTextField *weakContext = subLabel;
    overlay.onChange = ^{
        ARRegions *view = weakRegions;
        weakUndo.enabled = view.selecting || view.regions.count;
        weakContext.stringValue = view.regions.count ?
             L(@"已隐藏窗口标题、网址及附加信息", @"Window, URL and extra context removed") : contextLine;
        weakHint.stringValue = view.selecting ? L(@"请选择另一个角，Esc 取消当前框", @"Select the other corner. Esc cancels this mask.")
            : view.regions.count ? [NSString stringWithFormat:L(@"已加 %ld 处固定遮挡 · 导出后请检查移动内容",@"%ld fixed masks · Check moving content after export."),(long)view.regions.count]
            : L(@"拖框或点两个角，遮挡整段录屏的固定位置", @"Drag or click two corners to mask an area throughout.");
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
    NSTextField *trimStart = [[NSTextField alloc] initWithFrame:NSMakeRect(126, 130, 78, 25)];
    NSTextField *trimEnd = [[NSTextField alloc] initWithFrame:NSMakeRect(210, 130, 78, 25)];
    trimStart.placeholderString = L(@"起点(秒)", @"Start (s)");
    trimEnd.placeholderString = L(@"终点(秒)", @"End (s)");
    NSButton *mute = [NSButton checkboxWithTitle:L(@"静音", @"Mute") target:nil action:nil];
    mute.frame = NSMakeRect(294, 130, 80, 25);
    ARActionButton *stamp = actionBtn(bg,L(@"标记时间",@"Timestamp"),NSMakeRect(W-138,130,118,25),self,@selector(insertVideoTime:),ARBtnSecondary,@"clock");
    stamp.enabled = self.previewPlayer != nil;
    [bg addSubview:trimStart]; [bg addSubview:trimEnd]; [bg addSubview:mute];
    trimStart.toolTip = trimEnd.toolTip = L(@"导出时裁剪，预览为原片", @"Trim on export. Preview plays original.");

    ARDynamicBox *fieldBox = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20, 74, W - 40, 46)];
    fieldBox.cornerRadius = 10;
    fieldBox.borderWidth = 1.0;
    fieldBox.borderColor = arCardBorder();
    fieldBox.bgColor = arCardBg();
    [bg addSubview:fieldBox];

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
        actionBtn(recFooter, sendTitle, NSMakeRect(W - 144, 14, 124, 32), self,
                  @selector(submitComposer:), ARBtnPrimary, @"paperplane.fill");
    sendBtn.cornerRadius = 8.5;
    sendBtn.toolTip=L(@"⌘↩ 发送，⌥↩ 加入队列",@"⌘↩ Send, ⌥↩ Queue");
    self.composeSendBtn = sendBtn;

    ARActionButton *queueBtn =
        actionBtn(recFooter, L(@"加入队列", @"Queue"), NSMakeRect(W - 246, 14, 94, 32),
                  self, @selector(queueComposer:), ARBtnSecondary, @"tray.and.arrow.down");
    queueBtn.cornerRadius = 8.5;
    self.composeQueueBtn = queueBtn;
    self.composeMdBtn = nil;
    [self reflowComposeFooterForLinked:linked];

    ARActionButton *cancelBtn =
        actionBtn(recFooter, L(@"丢弃", @"Discard"), NSMakeRect(20, 14, 72, 32), self,
                  @selector(cancelComposer:), ARBtnSubtle, nil);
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
        double start = trimStart.doubleValue, end = trimEnd.doubleValue;
        if (start < 0 || (start > 0 && start >= durMs / 1000.0) || (trimEnd.stringValue.length && (end <= start || end > durMs / 1000.0)) ||
            (trimStart.stringValue.length && ![[NSPredicate predicateWithFormat:@"SELF MATCHES %@", @"[0-9]+([.][0-9]+)?"] evaluateWithObject:trimStart.stringValue]) ||
            (trimEnd.stringValue.length && ![[NSPredicate predicateWithFormat:@"SELF MATCHES %@", @"[0-9]+([.][0-9]+)?"] evaluateWithObject:trimEnd.stringValue])) {
            alert(L(@"请检查裁剪时间", @"Check trim times"), L(@"起点需小于终点，单位为秒。", @"Enter start and end in seconds."));
            continue;
        }
        info[@"trim_start"] = @(start); info[@"trim_end"] = @(end);
        info[@"mute"] = @(mute.state == NSControlStateValueOn);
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

