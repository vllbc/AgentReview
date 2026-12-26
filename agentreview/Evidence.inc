// Included inside Desk. Only metadata crosses the private preview RPC. The
// reviewed fields are kept in memory, never in the durable queue index.
- (void)finishEvidence:(NSButton *)sender {
    if (NSApp.modalWindow==sender.window) [NSApp stopModalWithCode:sender.tag];
}

- (void)evidenceText:(NSString *)string title:(NSString *)title inView:(NSView *)parent frame:(NSRect)frame {
    ARDynamicBox *background=[[ARDynamicBox alloc] initWithFrame:frame];
    background.bgColor=arCardBg();
    background.borderColor=arCardBorder();
    background.borderWidth=0.85;
    background.cornerRadius=10;
    [parent addSubview:background];
    NSScrollView *scroll=[[NSScrollView alloc] initWithFrame:NSInsetRect(background.bounds,6,6)];
    scroll.drawsBackground=NO;
    scroll.hasVerticalScroller=YES;
    scroll.autohidesScrollers=YES;
    scroll.scrollerStyle=NSScrollerStyleOverlay;
    NSTextView *text=[[NSTextView alloc] initWithFrame:scroll.contentView.bounds];
    text.drawsBackground=NO;
    text.editable=NO;
    text.selectable=YES;
    text.verticallyResizable=YES;
    text.horizontallyResizable=NO;
    text.autoresizingMask=NSViewWidthSizable;
    text.maxSize=NSMakeSize(CGFLOAT_MAX,CGFLOAT_MAX);
    text.textContainer.containerSize=NSMakeSize(NSWidth(text.bounds),CGFLOAT_MAX);
    text.textContainer.widthTracksTextView=YES;
    text.textContainerInset=NSMakeSize(6,10);
    text.accessibilityLabel=title;
    NSMutableAttributedString *rich=[NSMutableAttributedString new];
    NSMutableParagraphStyle *keyStyle=[NSMutableParagraphStyle new];
    keyStyle.paragraphSpacing=2;
    keyStyle.paragraphSpacingBefore=8;
    NSMutableParagraphStyle *firstKeyStyle=[NSMutableParagraphStyle new];
    firstKeyStyle.paragraphSpacing=2;
    NSMutableParagraphStyle *valStyle=[NSMutableParagraphStyle new];
    valStyle.paragraphSpacing=4;
    valStyle.lineSpacing=2;
    NSArray<NSString *> *blocks=[(string ?: @"") componentsSeparatedByString:@"\n\n"];
    BOOL structured=blocks.count>1 || [(string ?: @"") containsString:@"\n"];
    if (!structured) {
        NSAttributedString *plain=[[NSAttributedString alloc] initWithString:string ?: @"" attributes:@{
            NSFontAttributeName:[NSFont systemFontOfSize:13],
            NSForegroundColorAttributeName:NSColor.labelColor,
            NSParagraphStyleAttributeName:valStyle}];
        [rich appendAttributedString:plain];
    } else {
        for (NSUInteger bi=0; bi<blocks.count; bi++) {
            NSString *blk=blocks[bi];
            NSRange nl=[blk rangeOfString:@"\n"];
            if (bi>0) [rich appendAttributedString:[[NSAttributedString alloc] initWithString:@"\n"]];
            if (nl.location!=NSNotFound) {
                NSString *k=[blk substringToIndex:nl.location];
                NSString *v=[blk substringFromIndex:nl.location+1];
                BOOL isMono=[v hasPrefix:@"http://"] || [v hasPrefix:@"https://"] || [k containsString:@"候选"] || [k containsString:@"Hint"];
                [rich appendAttributedString:[[NSAttributedString alloc] initWithString:[k stringByAppendingString:@"\n"] attributes:@{
                    NSFontAttributeName:[NSFont systemFontOfSize:11 weight:NSFontWeightMedium],
                    NSForegroundColorAttributeName:NSColor.secondaryLabelColor,
                    NSParagraphStyleAttributeName:bi==0 ? firstKeyStyle : keyStyle}]];
                [rich appendAttributedString:[[NSAttributedString alloc] initWithString:v attributes:@{
                    NSFontAttributeName:isMono ? [NSFont monospacedSystemFontOfSize:11.5 weight:NSFontWeightRegular]
                                               : [NSFont systemFontOfSize:12.5 weight:NSFontWeightRegular],
                    NSForegroundColorAttributeName:NSColor.labelColor,
                    NSParagraphStyleAttributeName:valStyle}]];
            } else {
                [rich appendAttributedString:[[NSAttributedString alloc] initWithString:blk attributes:@{
                    NSFontAttributeName:[NSFont systemFontOfSize:12.5 weight:NSFontWeightRegular],
                    NSForegroundColorAttributeName:NSColor.secondaryLabelColor,
                    NSParagraphStyleAttributeName:valStyle}]];
            }
        }
    }
    [text.textStorage setAttributedString:rich];
    [text.layoutManager ensureLayoutForTextContainer:text.textContainer];
    [text sizeToFit];
    scroll.documentView=text;
    [background addSubview:scroll];
    CGFloat contentH = NSHeight(text.frame);
    CGFloat viewH = NSHeight(scroll.contentView.bounds);
    if (contentH > viewH + 2.0) {
        ARScrollFadeView *fade = [[ARScrollFadeView alloc]
            initWithFrame:NSMakeRect(1.5, 1.5, NSWidth(background.bounds) - 3.0, 28.0)];
        fade.fadeColor = arCardBg();
        fade.cornerRadius = 8.5;
        [background addSubview:fade];
        scroll.contentView.postsBoundsChangedNotifications = YES;
        __weak NSScrollView *wScroll = scroll;
        __weak NSView *wFade = fade;
        [NSNotificationCenter.defaultCenter addObserverForName:NSViewBoundsDidChangeNotification
                                                        object:scroll.contentView
                                                         queue:NSOperationQueue.mainQueue
                                                    usingBlock:^(NSNotification *n) {
                                                      NSScrollView *s = wScroll;
                                                      NSView *f = wFade;
                                                      if (!s || !f) return;
                                                      NSRect vis = s.documentVisibleRect;
                                                      CGFloat docH = NSHeight(s.documentView.bounds);
                                                      f.hidden = (NSMaxY(vis) >= docH - 6.0);
                                                    }];
        dispatch_async(dispatch_get_main_queue(), ^{
          [wScroll flashScrollers];
        });
    }
}

- (NSString *)evidenceSummary:(NSDictionary *)row {
    NSDictionary *f=row[@"context"];
    NSMutableArray *parts=[NSMutableArray array];
    if ([row[@"masked"] boolValue]) [parts addObject:L(@"已应用遮挡",@"Masks applied")];
    if ([f[@"minimal"] boolValue] || [row[@"masked"] boolValue])
        [parts addObject:L(@"不附带窗口标题、路径、元素、OCR 或源码。",
                           @"No window title, path, element, OCR or source hints.")];
    NSDictionary *names=@{
        @"application":L(@"应用",@"App"),@"bundle_id":L(@"应用标识",@"Bundle ID"),
        @"window":L(@"窗口",@"Window"),@"document":L(@"文档",@"Document"),@"url":L(@"网页",@"Web page"),
        @"element":L(@"界面元素",@"Element"),@"ocr_text":L(@"图片文字 · OCR",@"Image text · OCR"),
        @"kind":L(@"选区类型",@"Selection"),@"cursor_hex":L(@"颜色",@"Color"),
        @"appearance":L(@"外观",@"Appearance"),@"screen_rect":L(@"屏幕位置",@"Screen region"),
        @"window_rect":L(@"窗口位置",@"Window bounds"),@"relative_box":L(@"相对位置",@"Relative region"),
        @"size_pt":L(@"尺寸 · pt",@"Size · pt"),@"scale":L(@"缩放",@"Scale")};
    for (NSString *key in @[@"application",@"window",@"document",@"url",@"element",@"ocr_text"]) {
        id v=f[key];
        if (!v) continue;
        if ([v isKindOfClass:NSDictionary.class]) {
            NSDictionary *labels=@{@"role":L(@"类型",@"Role"),@"subrole":L(@"子类型",@"Subrole"),
                @"title":L(@"标题",@"Title"),@"text":L(@"文字",@"Text"),@"description":L(@"说明",@"Description"),
                @"dom_id":L(@"元素 ID",@"Element ID"),@"dom_classes":L(@"样式类",@"CSS classes"),
                @"ancestor_path":L(@"上级元素",@"Parents")};
            NSMutableArray *lines=[NSMutableArray array];
            for (NSString *k in [[v allKeys] sortedArrayUsingSelector:@selector(compare:)]) {
                id value=v[k];
                if ([value isKindOfClass:NSArray.class]) value=[value componentsJoinedByString:@" › "];
                [lines addObject:[NSString stringWithFormat:@"%@ · %@",labels[k] ?: k,value]];
            }
            v=[lines componentsJoinedByString:@"\n"];
        }
        [parts addObject:[NSString stringWithFormat:@"%@\n%@",names[key],v]];
    }
    if (f[@"review_id"]) {
        NSString *ref = [f[@"deliverable_path"] length] ? f[@"deliverable_path"]
                        : ([f[@"deliverable_url"] length] ? f[@"deliverable_url"]
                                                          : (f[@"deliverable_name"] ?: @""));
        [parts addObject:[NSString stringWithFormat:L(@"关联交付物\n%@ (review %@ · v%@)",
                                                      @"Bound deliverable\n%@ (review %@ · v%@)"),
                                                    ref, f[@"review_id"], f[@"review_version"] ?: @1]];
    }
    if ([f[@"document_match"] isKindOfClass:NSDictionary.class]) {
        NSDictionary *dm = f[@"document_match"];
        NSString *reason = dm[@"reason"] ?: @"";
        NSString *lbl = dm[@"match_label"] ?: L(@"推测定位", @"Inferred");
        [parts addObject:[NSString stringWithFormat:L(@"文档定位 · %@\n%@", @"Document match · %@\n%@"),
                                                    lbl, reason]];
    }
    for (NSDictionary *hint in f[@"source_candidates"]) {
        [parts addObject:[NSString stringWithFormat:L(@"搜索候选 · %@:%@\n%@\n%@",@"Search hint · %@:%@\n%@\n%@"),
            hint[@"path"],hint[@"line"],[hint[@"reasons"] componentsJoinedByString:@" · "] ?: @"",hint[@"snippet"] ?: @""]];
    }
    NSMutableArray *layout=[NSMutableArray array];
    for (NSString *key in @[@"bundle_id",@"kind",@"cursor_hex",@"appearance",@"screen_rect",@"window_rect",
                             @"relative_box",@"size_pt",@"scale"]) {
        id v=f[key];
        if (!v) continue;
        if ([v isKindOfClass:NSArray.class]) v=[v componentsJoinedByString:@", "];
        [layout addObject:[NSString stringWithFormat:@"%@ · %@",names[key],v]];
    }
    if (layout.count) [parts addObject:[NSString stringWithFormat:@"%@\n%@",
        L(@"技术参数",@"Details"), [layout componentsJoinedByString:@"\n"]]];
    return parts.count ? [parts componentsJoinedByString:@"\n\n"] : L(@"无附加信息",@"No additional context");
}

- (AVPlayerView *)drawEvidence:(NSWindow *)panel rows:(NSArray *)rows at:(NSUInteger)idx
                         items:(NSArray *)items currentImage:(NSImage *)current {
    NSRect bounds=panel.contentView.bounds;
    CGFloat w=NSWidth(bounds),h=NSHeight(bounds),middle=floor(w*0.47),left=middle-32;
    ARSheet *root=[[ARSheet alloc] initWithFrame:bounds];
    panel.contentView=root;
    NSDictionary *entry=items[idx],*row=rows[idx];
    BOOL video=[row[@"kind"] isEqual:@"recording"];
    NSString *destLabel =
        (self.activeReview && [self.activeReview[@"agent_label"] length])
            ? self.activeReview[@"agent_label"]
            : (self.label ?: @"Agent");
    NSString *receiver=[self currentDestination].length ? destLabel : L(@"手动复制",@"Manual copy");
    NSString *title=[NSString stringWithFormat:L(@"本次发送给 %@",@"Sending to %@"),receiver];
    if (![self currentDestination].length) title=L(@"本次复制的批注",@"Notes to copy");
    iconBadge(root,@"eye",arAccentBlue(),NSMakeRect(20,18,34,34));
    caption(root,title,NSMakeRect(66,15,w-240,23),16,YES).toolTip=title;
    caption(root,L(@"预览后不会自动增加 OCR、窗口或源码。",@"No new OCR, window details or code will be added."),
            NSMakeRect(66,40,w-238,18),12,NO);
    NSString *count=[NSString stringWithFormat:@"%lu / %lu",(unsigned long)idx+1,(unsigned long)rows.count];
    caption(root,count,NSMakeRect(w-123,26,70,22),13,YES).alignment=NSTextAlignmentCenter;
    for (NSInteger i=0;i<2;i++) {
        ARActionButton *btn=actionBtn(root,@"",NSMakeRect(w-(i?51:157),21,31,30),self,
            @selector(finishEvidence:),ARBtnSecondary,i?@"chevron.right":@"chevron.left");
        btn.tag=i?41:40;
        btn.enabled=i?idx+1<rows.count:idx>0;
        btn.accessibilityLabel=i?L(@"下一项",@"Next item"):L(@"上一项",@"Previous item");
        btn.toolTip=btn.accessibilityLabel;
        btn.keyEquivalent=[NSString stringWithFormat:@"%C",(unichar)(i?NSRightArrowFunctionKey:NSLeftArrowFunctionKey)];
        btn.keyEquivalentModifierMask=0;
    }
    hairline(root,0,70,w);
    caption(root,video?L(@"录屏 · 附关键帧",@"Recording and keyframes"):L(@"批注截图",@"Annotated image"),
            NSMakeRect(20,84,left,20),13,YES);
    caption(root,L(@"随附信息",@"Included context"),NSMakeRect(middle+8,84,w-middle-28,20),13,YES);
    CGFloat stageH=h-337;
    ARDynamicBox *stage=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(20,112,left,stageH)];
    stage.bgColor=arStageBg();
    stage.cornerRadius=10;
    stage.borderColor=arCardBorder();
    stage.borderWidth=.8;
    [root addSubview:stage];
    AVPlayerView *player=nil;
    NSString *path=entry[@"video_path"];
    if (video && arPrivateFile(path,2LL*1024*1024*1024) &&
        [path.stringByDeletingLastPathComponent isEqual:supportDir()] &&
        [[NSUUID alloc] initWithUUIDString:path.lastPathComponent.stringByDeletingPathExtension]) {
        player=[[AVPlayerView alloc] initWithFrame:NSInsetRect(stage.bounds,4,4)];
        player.controlsStyle=AVPlayerViewControlsStyleInline;
        player.showsSharingServiceButton=NO;
        player.showsFullScreenToggleButton=NO;
        player.player=[AVPlayer playerWithURL:[NSURL fileURLWithPath:path]];
        [stage addSubview:player];
    } else {
        NSImage *img=idx+1==items.count ? current : nil;
        if (!img) {
            NSData *bytes=entry[@"stored_image"] ? arReadQueueImage(entry,NO) :
                [entry[@"png"] isKindOfClass:NSData.class] ? entry[@"png"] :
                [entry[@"png"] isKindOfClass:NSString.class] ? [[NSData alloc] initWithBase64EncodedString:entry[@"png"] options:0] : nil;
            if (bytes) img=[[NSImage alloc] initWithData:bytes];
        }
        if (img) {
            NSRect inner = NSInsetRect(stage.bounds, 12, 12);
            NSSize isz = img.size;
            CGFloat sc = (isz.width > 0 && isz.height > 0)
                             ? MIN(inner.size.width / isz.width, inner.size.height / isz.height)
                             : 1.0;
            CGFloat fw = MAX(24, round(isz.width * sc));
            CGFloat fh = MAX(24, round(isz.height * sc));
            NSRect imgFrame = NSMakeRect(round(inner.origin.x + (inner.size.width - fw) * 0.5),
                                         round(inner.origin.y + (inner.size.height - fh) * 0.5), fw, fh);
            ARDynamicBox *clipBox = [[ARDynamicBox alloc] initWithFrame:imgFrame];
            clipBox.bgColor = arCardBg();
            clipBox.borderColor = arCardBorder();
            clipBox.borderWidth = 1.0;
            clipBox.cornerRadius = 7.0;
            clipBox.wantsLayer = YES;
            clipBox.layer.cornerRadius = 7.0;
            clipBox.layer.masksToBounds = YES;
            NSImageView *view=[NSImageView imageViewWithImage:img];
            view.frame=NSInsetRect(clipBox.bounds, 0.5, 0.5);
            view.imageScaling=NSImageScaleProportionallyUpOrDown;
            view.wantsLayer = YES;
            view.layer.cornerRadius = 6.5;
            view.layer.masksToBounds = YES;
            view.accessibilityLabel=L(@"待发送的截图",@"Queued screenshot");
            [clipBox addSubview:view];
            [stage addSubview:clipBox];
        } else {
            caption(stage,L(@"附件不可用，请重新选择",@"Attachment unavailable. Select again."),
                NSMakeRect(4,stageH/2-10,left-8,20),12,NO).alignment=NSTextAlignmentCenter;
        }
    }
    NSString *note=L(@"批注意见",@"Your note");
    caption(root,note,NSMakeRect(20,h-215,left,20),13,YES);
    [self evidenceText:[row[@"text"] length] ? row[@"text"] : L(@"尚未填写意见",@"No note yet")
                 title:note inView:root frame:NSMakeRect(20,h-188,left,92)];
    [self evidenceText:[self evidenceSummary:row] title:L(@"随附信息",@"Included context")
                inView:root frame:NSMakeRect(middle+8,112,w-middle-28,h-208)];
    NSTextField *footHint = caption(root,L(@"精简后保留图片或视频、意见、应用和位置。附件会使用本机路径。",
                   @"Minimal keeps media, notes, app and geometry. Attachments use local file paths."),
            NSMakeRect(20,h-85,w-40,17),11.5,NO);
    footHint.textColor = NSColor.tertiaryLabelColor;
    hairline(root,0,h-58,w);
    actionBtn(root,L(@"精简整批",@"Minimize All"),NSMakeRect(20,h-44,142,31),self,@selector(finishEvidence:),
              ARBtnSecondary,@"eye.slash").tag=42;
    if (current && idx+1==rows.count)
        actionBtn(root,L(@"仅复制这张图",@"Copy Image Only"),NSMakeRect(172,h-44,168,31),self,
            @selector(finishEvidence:),ARBtnSecondary,@"doc.on.doc").tag=43;
    ARActionButton *back=actionBtn(root,L(@"返回编辑",@"Back to Editing"),NSMakeRect(w-172,h-44,152,31),self,
        @selector(finishEvidence:),ARBtnPrimary,nil);
    back.tag=NSModalResponseCancel;
    back.keyEquivalent=@"\e";
    back.keyEquivalentModifierMask=0;
    return player;
}

- (void)previewQueuedEvidence:(id)sender { [self reviewEvidenceIncludingDraft:NO]; }
- (void)previewEvidence:(id)sender { [self reviewEvidenceIncludingDraft:YES]; }

- (void)reviewEvidenceIncludingDraft:(BOOL)compose {
    if (self.sending || self.binding || self.queueReadOnly || (compose && ![self readyToExport])) return;
    NSString *target=[self currentDestination];
    BOOL practice=compose && [self.composeActiveInfo[@"practice"] boolValue];
    NSArray *queued=practice ? @[] : [self matchingQueue:NO];
    NSMutableArray *items=[queued mutableCopy];
    NSImage *current=nil;
    if (compose) {
        if (!self.activeCanvas || ![self.composeActiveInfo[@"target"] isEqual:target]) return;
        [self.activeCanvas commitInlineText];
        current=[self.activeCanvas renderedImage];
        if (!current) { NSBeep(); return; }
        [items addObject:self.composeActiveInfo];
    }
    if (!items.count) return;
    NSMutableArray *request=[NSMutableArray array];
    for (NSMutableDictionary *item in items) {
        NSMutableDictionary *row=[item mutableCopy];
        if (compose && item==self.composeActiveInfo) {
            [self prepareEvidence:row];
            row[@"text"]=arRedactedText(self.activeField.stringValue);
        }
        [row removeObjectsForKeys:@[@"png",@"raw_png",@"safe_baseline_png",@"keyframe_paths",@"receiver_label"]];
        if (row[@"video_path"]) row[@"video_path"]=@"recording";
        [request addObject:row];
    }
    CGFloat height=MIN(568,MAX(448,NSHeight((NSApp.keyWindow.screen ?: NSScreen.mainScreen).visibleFrame)-56));
    NSPanel *panel=[[NSPanel alloc] initWithContentRect:NSMakeRect(0,0,656,height)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskFullSizeContentView
        backing:NSBackingStoreBuffered defer:NO];
    panel.title=L(@"发送预览",@"Review attachments");
    panel.titleVisibility=NSWindowTitleHidden;
    panel.titlebarAppearsTransparent=YES;
    panel.releasedWhenClosed=NO;
    panel.movableByWindowBackground=YES;
    panel.level=MAX(NSFloatingWindowLevel, NSApp.keyWindow.level+1);
    [self centerPanelOnActiveScreen:panel];
    ARSheet *loading=[[ARSheet alloc] initWithFrame:panel.contentView.bounds];
    panel.contentView=loading;
    caption(loading,L(@"正在核对本次发送的内容…",@"Reviewing attachments…"),
       NSMakeRect(20,height/2-22,616,24),15,YES).alignment=NSTextAlignmentCenter;
    ARActionButton *cancel=actionBtn(loading,L(@"返回",@"Back"),NSMakeRect(278,height/2+22,100,30),
                                      self,@selector(finishEvidence:),ARBtnSecondary,nil);
    cancel.tag=NSModalResponseCancel;
    cancel.keyEquivalent=@"\e"; cancel.keyEquivalentModifierMask=0;
    __block NSDictionary *result=nil;
    __block BOOL closed=NO;
    BOOL originalBusy=self.busy;
    self.busy=YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:@{@"client":@"preview_evidence",@"items":request,@"target":target}];
        CFRunLoopPerformBlock(CFRunLoopGetMain(),(__bridge CFArrayRef)@[NSModalPanelRunLoopMode,NSDefaultRunLoopMode],^{
            if (closed) return;
            result=reply;
            if (NSApp.modalWindow==panel) [NSApp stopModalWithCode:NSModalResponseOK];
        });
        CFRunLoopWakeUp(CFRunLoopGetMain());
    });
    NSModalResponse choice=[NSApp runModalForWindow:panel];
    closed=YES;
    self.busy=originalBusy;
    if (choice!=NSModalResponseOK) { [panel orderOut:nil]; return; }
    NSArray *rows=result[@"items"];
    if (![target isEqual:[self currentDestination]] || (!practice && ![queued isEqual:[self matchingQueue:NO]]) ||
        ![rows isKindOfClass:NSArray.class] || rows.count!=items.count) {
        [panel orderOut:nil];
        alert(L(@"无法核对批注",@"Could not review the batch"),result[@"error"] ?:
            L(@"接收者或队列已变动，请重新预览。",@"The receiver or queue changed. Please review again."));
        return;
    }
    // Freeze the allowlist before processing another event, even if the
    // speculative OCR and source lookup are still running in the background.
    for (NSUInteger i=0;i<rows.count;i++) {
        NSMutableDictionary *item=items[i];
        item[@"evidence_reviewed"]=@YES;
        if ([rows[i][@"approval"] isKindOfClass:NSDictionary.class])
            item[@"approved_context"]=rows[i][@"approval"];
        else item[@"minimal"]=@YES;
    }
    NSUInteger idx=compose?rows.count-1:0;
    self.busy=YES;
    for (;;) {
        @autoreleasepool {
            AVPlayerView *movie=[self drawEvidence:panel rows:rows at:idx items:items currentImage:current];
            choice=[NSApp runModalForWindow:panel];
            [movie.player pause];
            movie.player=nil;
        }
        if (choice==40 && idx>0) idx--;
        else if (choice==41 && idx+1<rows.count) idx++;
        else break;
    }
    [panel orderOut:nil];
    self.busy=originalBusy;
    if (choice==42) {
        for (NSMutableDictionary *item in items) {
            item[@"minimal"]=@YES;
            [item removeObjectsForKeys:@[@"approved_context",@"window",@"document",@"url",@"element",@"element_label",
                @"source_candidates",@"source_project",@"project",@"ocr_text",@"cursor_hex",@"raw_png"]];
        }
        if (compose) {
            self.composeSourceBtn.hidden=YES;
            self.composeSourcePath=nil;
            self.composeSubLabel.toolTip=nil;
            self.composeSubLabel.stringValue=L(@"仅图片、意见、应用和位置",@"Image, note, app and geometry only");
        }
    }
    if (queued.count) {
        // Undoing an older edit must not bypass a new preview.
        self.queueEdited=nil;
        self.queueEditBefore=nil;
        [self saveQueueToDisk];
        if (self.queueWindow.isVisible) [self redrawQueueWindow];
    }
    if (choice==43 && compose) [self copyAnnotatedImage:nil];
}
