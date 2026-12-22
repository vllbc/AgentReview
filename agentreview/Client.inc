// Included in Desk. Only the Python bridge reads agent session metadata.
- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    [self showClient:nil];
    return NO;
}
- (void)showClient:(id)sender {
    if (self.busy || self.recSession)
        return;
    if (!self.client) {
        ARClientWindow *win = [[ARClientWindow alloc]
            initWithContentRect:NSMakeRect(0, 0, 888, 592)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable |
                                NSWindowStyleMaskFullSizeContentView
                        backing:NSBackingStoreBuffered
                          defer:NO];
        __weak Desk *weakSelf = self;
        win.onFocusSearch = ^{
          if (weakSelf.showingHistory && weakSelf.historySearch)
              [weakSelf.client makeFirstResponder:weakSelf.historySearch];
          else if (weakSelf.search && !weakSelf.showingSettings && !weakSelf.showingHistory)
              [weakSelf.client makeFirstResponder:weakSelf.search];
        };
        win.onKeyNav = ^BOOL(NSEvent *ev) {
          Desk *s = weakSelf;
          if (!s || s.binding || s.showingSettings)
              return NO;
          // Do not intercept while hotkey recorder or CJK IME composition is active
          if ([s.client.firstResponder isKindOfClass:ARHotkeyRecorderButton.class])
              return NO;
          if ([s.client.firstResponder isKindOfClass:NSTextView.class] &&
              [(NSTextView *)s.client.firstResponder hasMarkedText])
              return NO;
          if (s.showingHistory) {
              if (ev.keyCode == kVK_Escape) {
                  if (s.selectedHistoryIndex >= 0) {
                      [s backToHistoryList:nil];
                      return YES;
                  }
                  if (s.historySearch.stringValue.length) {
                      s.historySearch.stringValue = @"";
                      [s.historySearchBar syncAccessories];
                      [s drawHistory];
                      return YES;
                  }
                  [s.client performClose:nil];
                  return YES;
              }
              return NO;
          }
          if (!s.filteredSessions.count) {
              if (ev.keyCode == kVK_Escape) {
                  if (s.search.stringValue.length) {
                      s.search.stringValue = @"";
                      [s.searchBar syncAccessories];
                      [s drawSessions];
                      return YES;
                  }
                  [s.client performClose:nil];
                  return YES;
              }
              return NO;
          }
          if (ev.keyCode == kVK_DownArrow || ev.keyCode == kVK_UpArrow) {
              NSInteger cur = s.chosen ? [s.filteredSessions indexOfObject:s.chosen] : NSNotFound;
              NSInteger next = 0;
              if (cur == NSNotFound) {
                  next = (ev.keyCode == kVK_DownArrow) ? 0
                                                       : ((NSInteger)s.filteredSessions.count - 1);
              } else {
                  next = cur + (ev.keyCode == kVK_DownArrow ? 1 : -1);
                  if (next < 0)
                      next = (NSInteger)s.filteredSessions.count - 1;
                  else if (next >= (NSInteger)s.filteredSessions.count)
                      next = 0;
              }
              NSDictionary *picked = s.filteredSessions[next];
              s.chosen = picked;
              s.connect.enabled = YES;
              s.notice.textColor = NSColor.secondaryLabelColor;
              s.notice.stringValue = [s.chosen[@"settled"] boolValue]
                                         ? L(@"发送后将继续这条已结束的 T3 对话",
                                             @"Sending will resume this settled T3 thread")
                                         : (s.chosen[@"title"] ?: @"");
              arHaptic(NSHapticFeedbackPatternAlignment);
              NSInteger origTag = [s.sessions indexOfObjectIdenticalTo:picked];
              NSView *doc = s.conversations.documentView;
              NSView *targetRow = nil;
              for (NSView *sub in doc.subviews) {
                  if (![sub isKindOfClass:ARRow.class])
                      continue;
                  ARRow *row = (ARRow *)sub;
                  BOOL sel = (origTag != NSNotFound && row.tag == origTag);
                  if (sel)
                      targetRow = row;
                  if (row.selectedRow != sel) {
                      row.selectedRow = sel;
                      NSView *chk = [row viewWithTag:901];
                      NSView *tLbl = nil;
                      for (NSView *sv in row.subviews) {
                          if ([sv.identifier isEqual:@"rightMeta"]) {
                              tLbl = sv;
                              break;
                          }
                      }
                      if (chk)
                          chk.hidden = !sel;
                      if (tLbl && chk) {
                          NSRect tf = tLbl.frame;
                          CGFloat rx = row.bounds.size.width - 38;
                          tf.origin.x = sel ? (rx - 22 - tf.size.width) : (rx - tf.size.width);
                          tLbl.frame = tf;
                      }
                      [row setNeedsDisplay:YES];
                  }
              }
              if (targetRow)
                  [targetRow scrollRectToVisible:NSInsetRect(targetRow.bounds, 0, -10)];
              return YES;
          }
          if (ev.keyCode == kVK_Return || ev.keyCode == kVK_ANSI_KeypadEnter) {
              if (!s.chosen && s.filteredSessions.count) {
                  s.chosen = s.filteredSessions.firstObject;
                  s.connect.enabled = YES;
              }
              if (s.connect.enabled) {
                  [s bindClient:nil];
                  return YES;
              }
          }
          if (ev.keyCode == kVK_Escape) {
              if (s.search.stringValue.length) {
                  s.search.stringValue = @"";
                  [s.searchBar syncAccessories];
                  [s drawSessions];
                  return YES;
              }
              [s.client performClose:nil];
              return YES;
          }
          return NO;
        };
        self.client = win;
        self.client.title = @"AgentReview";
        self.client.titleVisibility = NSWindowTitleHidden;
        self.client.titlebarAppearsTransparent = YES;
        self.client.minSize = NSMakeSize(780, 540);
        self.client.releasedWhenClosed = NO;
        self.client.delegate = self;
        [self.client center];
        [self.client setFrameAutosaveName:@"AgentReviewClientV2"];
        ARStack *root = [[ARStack alloc] initWithFrame:NSMakeRect(0, 0, 888, 592)];
        root.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        self.client.contentView = root;
        self.sidebar = [[ARSidebar alloc] initWithFrame:NSMakeRect(0, 0, 224, 592)];
        self.sidebar.autoresizingMask = NSViewHeightSizable;
        [root addSubview:self.sidebar];
        self.detail = [[ARSheet alloc] initWithFrame:NSMakeRect(224, 0, 664, 592)];
        self.detail.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        [root addSubview:self.detail];
        ARDynamicBox *div = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(223, 0, 1, 592)];
        div.bgColor = arHairlineColor();
        div.autoresizingMask = NSViewHeightSizable;
        [root addSubview:div];
    }
    [NSApp activateIgnoringOtherApps:YES];
    if (self.client.isMiniaturized)
        [self.client deminiaturize:nil];
    [self.client makeKeyAndOrderFront:nil];
    [self syncFloatingDock];
    if (!self.agentRows.count || (!self.showingSettings && !self.showingHistory))
        [self refreshCatalog:nil];
}
- (void)windowDidBecomeKey:(NSNotification *)note {
    if (note.object != self.client)
        return;
    if (self.showingSettings) {
        [self general:nil];
    } else if (!self.showingHistory && self.selectedAgent) {
        [self refreshLiveSessionsSilently];
        [self ensureLiveSessionsTimer];
    }
}
- (void)windowDidEndLiveResize:(NSNotification *)note {
    if (note.object != self.client)
        return;
    [self drawSidebar];
    if (self.showingSettings)
        [self general:nil];
    else if (self.showingHistory)
        [self drawHistory];
    else if (self.selectedAgent)
        [self layoutDetailForSessions];
}
- (void)windowWillClose:(NSNotification *)note {
    if (note.object == self.client) {
        self.loadID++;
        [self stopLiveSessionsTimer];
    }
}
- (void)stopLiveSessionsTimer {
    if (self.liveSessionsTimer) {
        [self.liveSessionsTimer invalidate];
        self.liveSessionsTimer = nil;
    }
}
- (void)ensureLiveSessionsTimer {
    if (self.liveSessionsTimer || !self.client.isVisible || self.showingSettings ||
        self.showingHistory)
        return;
    NSString *key = self.selectedAgent[@"id"] ?: @"";
    if (!key.length || [key isEqual:@"manual"] || [key hasPrefix:@"online:"])
        return;
    self.liveSessionsTimer =
        [NSTimer scheduledTimerWithTimeInterval:1.2
                                         target:self
                                       selector:@selector(refreshLiveSessionsSilently)
                                       userInfo:nil
                                        repeats:YES];
}
static BOOL sessionsListChanged(NSArray *a, NSArray *b) {
    if (a.count != b.count)
        return YES;
    NSUInteger check = MIN(a.count, 40);
    for (NSUInteger i = 0; i < check; i++) {
        NSDictionary *da = a[i], *db = b[i];
        if (![(da[@"id"] ?: @"") isEqual:(db[@"id"] ?: @"")] ||
            ![(da[@"title"] ?: @"") isEqual:(db[@"title"] ?: @"")] ||
            ![(da[@"project"] ?: @"") isEqual:(db[@"project"] ?: @"")])
            return YES;
    }
    return NO;
}
- (void)refreshLiveSessionsSilently {
    if (!self.client.isVisible || self.showingSettings || self.showingHistory || self.binding)
        return;
    NSString *agentKey = self.selectedAgent[@"id"] ?: @"";
    if (!agentKey.length || [agentKey isEqual:@"manual"] || [agentKey hasPrefix:@"online:"])
        return;
    NSString *folderCopy = self.folder ?: @"";
    NSString *cacheKey = [NSString stringWithFormat:@"%@::%@", agentKey, folderCopy];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{
          @"client" : @"sessions",
          @"agent" : agentKey,
          @"folder" : folderCopy
      }];
      NSArray *fresh = [reply[@"sessions"] isKindOfClass:NSArray.class] ? reply[@"sessions"] : nil;
      if (!fresh)
          return;
      dispatch_async(dispatch_get_main_queue(), ^{
        if (!self.client.isVisible || self.showingSettings || self.showingHistory || self.binding)
            return;
        if (![(self.selectedAgent[@"id"] ?: @"") isEqualToString:agentKey])
            return;
        if (![(self.folder ?: @"") isEqualToString:folderCopy])
            return;
        self.sessionMemCache[cacheKey] = fresh;
        if (!sessionsListChanged(self.sessions, fresh))
            return;
        NSPoint savedScroll = self.conversations.contentView.bounds.origin;
        NSString *chosenID = self.chosen[@"id"];
        self.sessions = fresh;
        if (chosenID.length) {
            NSDictionary *still = nil;
            for (NSDictionary *item in fresh) {
                if ([(item[@"id"] ?: @"") isEqualToString:chosenID]) {
                    still = item;
                    break;
                }
            }
            self.chosen = still;
            self.connect.enabled = (still != nil);
        }
        [self drawSessions];
        if (savedScroll.y > 0) {
            CGFloat maxY = MAX(0, self.conversations.documentView.bounds.size.height -
                                      self.conversations.contentView.bounds.size.height);
            [self.conversations.contentView
                scrollToPoint:NSMakePoint(0, MIN(savedScroll.y, maxY))];
            [self.conversations reflectScrolledClipView:self.conversations.contentView];
        }
      });
    });
}
- (void)clientRequest:(NSDictionary *)payload done:(void (^)(NSDictionary *))done {
    NSUInteger generation = ++self.loadID;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *result = [self bridge:payload];
      dispatch_async(dispatch_get_main_queue(), ^{
        if (generation != self.loadID)
            return;
        if (!result || result[@"error"]) {
            self.notice.stringValue = result[@"error"] ?: @"无法连接本地服务，请重试";
            self.notice.textColor = NSColor.systemRedColor;
            return;
        }
        done(result);
      });
    });
}
- (void)refreshCatalog:(id)sender {
    if (self.binding)
        return;
    BOOL force = sender != nil;
    if (force) {
        [self.sessionMemCache removeAllObjects];
        self.showingSettings = NO;
        self.showingHistory = NO;
    }
    if (!self.agentRows.count) {
        [self drawSidebar];
        self.detail.subviews = @[];
        self.notice = caption(self.detail, L(@"正在检测本机 Agent…", @"Scanning local agents…"),
                              NSMakeRect(28, 36, 540, 22), 14, NO);
    }
    [self clientRequest:@{
        @"client" : @"catalog",
        @"target" : self.target ?: @"",
        @"force" : @(force)
    }
                   done:^(NSDictionary *data) {
                     self.agentRows = data[@"agents"] ?: @[];
                     self.activeAgent = data[@"active"];
                     self.activeSession = data[@"session"];
                     self.hasFfmpeg = [data[@"ffmpeg"] boolValue];
                     if ([data[@"version"] isKindOfClass:NSString.class])
                         self.appVersion = data[@"version"];
                     if ([data[@"integrations"] isKindOfClass:NSDictionary.class])
                         self.integrations = data[@"integrations"];
                     if ([data[@"storage"] isKindOfClass:NSDictionary.class])
                         self.storageStats = data[@"storage"];
                     if ([data[@"token_savings"] isKindOfClass:NSDictionary.class])
                         self.tokenSavings = data[@"token_savings"];
                     self.signingStable = [data[@"signing_stable"] boolValue];
                     if (self.showingSettings || self.showingHistory) {
                         [self drawSidebar];
                         return;
                     }
                     NSDictionary *first = self.agentRows.firstObject;
                     for (NSDictionary *item in self.agentRows)
                         if ([item[@"id"] isEqual:self.activeAgent])
                             first = item;
                     if (first)
                         [self displayAgent:first];
                   }];
}
- (void)drawSidebar {
    NSView *side = self.sidebar;
    if (!side)
        return;
    CGFloat sw = side.bounds.size.width;
    CGFloat sh = side.bounds.size.height;
    side.subviews = @[];

    // Branded header nestled cleanly beneath macOS traffic lights
    ARBadgeIcon *brandBadge =
        iconBadge(side, @"viewfinder", arAccentBlue(), NSMakeRect(16, 40, 26, 26));
    brandBadge.brandStyle = YES;
    brandBadge.cornerRadius = 7.5;
    NSTextField *brand = caption(side, @"AgentReview", NSMakeRect(49, 43, 110, 20), 14, YES);
    brand.font = [NSFont systemFontOfSize:14 weight:NSFontWeightBold];
    NSString *verTag =
        [NSString stringWithFormat:@"v%@", self.appVersion ?: @"0.6"];
    ARPillView *verPill = pillBadge(side, verTag, NSMakeRect(sw - 62, 44, 48, 18),
                                    NSColor.secondaryLabelColor, arSubtleSurface());
    verPill.font = [NSFont monospacedDigitSystemFontOfSize:10.5 weight:NSFontWeightMedium];
    verPill.borderColor = arCardBorder();

    NSTextField *small =
        caption(side, L(@"接收批注", @"RECEIVERS"), NSMakeRect(18, 80, 130, 15), 11, YES);
    small.textColor = NSColor.secondaryLabelColor;
    ARActionButton *refresh =
        actionBtn(side, @"", NSMakeRect(sw - 38, 74, 24, 24), self, @selector(refreshCatalog:),
                  ARBtnGhost, @"arrow.clockwise");
    refresh.cornerRadius = 6;
    refresh.toolTip = L(@"重新检测 Agent 和在线对话", @"Rescan local coding agents");

    CGFloat bottomReserved = 108;
    CGFloat listTop = 104;
    CGFloat listH = MAX(120, sh - listTop - bottomReserved);
    NSScrollView *list = scroller(side, NSMakeRect(10, listTop, sw - 20, listH));
    list.documentView.frame = NSMakeRect(0, 0, sw - 20, MAX(listH, 42 * self.agentRows.count));
    NSInteger n = 0;
    NSDictionary *symbols = @{
        @"t3" : @"bubble.left.and.bubble.right.fill",
        @"claude" : @"sun.max.fill",
        @"codex" : @"terminal.fill",
        @"pi" : @"command",
        @"agy" : @"paperplane.fill",
        @"manual" : @"doc.on.doc.fill",
        @"gemini" : @"sparkles"
    };
    CGFloat rowW = sw - 22;
    for (NSDictionary *item in self.agentRows) {
        NSString *key = item[@"id"];
        BOOL selected =
            !self.showingSettings && !self.showingHistory && [key isEqual:self.selectedAgent[@"id"]];
        ARRow *row = choiceRow(list.documentView, NSMakeRect(0, n * 42, rowW, 38), self,
                               @selector(selectAgent:), n, selected, item[@"name"]);
        NSString *sym = symbols[key] ?: @"dot.radiowaves.left.and.right";
        agentIconBadge(row, key, item[@"app"], sym, NSMakeRect(10, 7, 24, 24));
        NSTextField *name = caption(row, item[@"name"], NSMakeRect(42, 9, rowW - 66, 19), 13,
                                    selected);
        name.textColor = NSColor.labelColor;
        if ([key isEqual:self.activeAgent]) {
            NSView *halo = [[NSView alloc] initWithFrame:NSMakeRect(rowW - 22, 12, 14, 14)];
            halo.wantsLayer = YES;
            halo.layer.cornerRadius = 7;
            halo.layer.backgroundColor = [NSColor.systemGreenColor colorWithAlphaComponent:0.22].CGColor;
            [row addSubview:halo];
            NSView *dot = [[NSView alloc] initWithFrame:NSMakeRect(rowW - 18.5, 15.5, 7, 7)];
            dot.wantsLayer = YES;
            dot.layer.cornerRadius = 3.5;
            dot.layer.backgroundColor = NSColor.systemGreenColor.CGColor;
            [row addSubview:dot];
        }
        if (selected)
            [row scrollRectToVisible:row.bounds];
        n++;
    }
    CGFloat footerTop = sh - bottomReserved;
    hairline(side, 16, footerTop, sw - 32);

    ARRow *hist = choiceRow(side, NSMakeRect(10, footerTop + 12, rowW, 38), self,
                            @selector(showHistory:), 0, self.showingHistory,
                            L(@"最近发送", @"History"));
    iconBadge(hist, @"clock.arrow.circlepath",
              self.showingHistory ? arAccentBlue() : NSColor.secondaryLabelColor,
              NSMakeRect(10, 7, 24, 24));
    NSTextField *histLbl = caption(hist, L(@"最近发送", @"History"), NSMakeRect(42, 9, rowW - 56, 19),
                                   13, self.showingHistory);
    histLbl.textColor = NSColor.labelColor;

    ARRow *general = choiceRow(side, NSMakeRect(10, footerTop + 56, rowW, 38), self,
                               @selector(general:), 0, self.showingSettings,
                               L(@"通用设置", @"Settings"));
    iconBadge(general, @"gearshape.fill",
              self.showingSettings ? arAccentBlue() : NSColor.secondaryLabelColor,
              NSMakeRect(10, 7, 24, 24));
    NSTextField *genLbl = caption(general, L(@"通用设置", @"Settings"),
                                  NSMakeRect(42, 9, rowW - 102, 19), 13, self.showingSettings);
    genLbl.textColor = NSColor.labelColor;
    if ([self.updateInfo[@"has_update"] boolValue]) {
        pillBadge(general, L(@"新版本", @"New"), NSMakeRect(rowW - 52, 9, 46, 19),
                  arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.16]);
    }
}
- (void)selectAgent:(NSButton *)btn {
    if (!self.binding && btn.tag >= 0 && btn.tag < (NSInteger)self.agentRows.count)
        [self displayAgent:self.agentRows[btn.tag]];
}
- (void)layoutDetailForSessions {
    if (!self.detail || !self.selectedAgent)
        return;
    NSString *savedSearch = self.search.stringValue ?: @"";
    [self buildAgentDetailView:savedSearch reload:NO];
}
- (void)displayAgent:(NSDictionary *)agent {
    self.loadID++;
    self.showingSettings = NO;
    self.showingHistory = NO;
    self.selectedAgent = agent;
    self.folder = nil;
    self.chosen = nil;
    self.sessions = @[];
    self.filteredSessions = @[];
    self.search = nil;
    NSString *key = agent[@"id"] ?: @"";
    if (!key.length || [key isEqual:@"manual"] || [key hasPrefix:@"online:"])
        [self stopLiveSessionsTimer];
    [self drawSidebar];
    [self buildAgentDetailView:@"" reload:YES];
}
- (void)buildAgentDetailView:(NSString *)searchText reload:(BOOL)reload {
    NSDictionary *agent = self.selectedAgent;
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width;
    CGFloat H = v.bounds.size.height;
    CGFloat pad = 28;
    v.subviews = @[];

    NSString *key = agent[@"id"];
    BOOL manual = [key isEqual:@"manual"], online = [key hasPrefix:@"online:"];
    NSDictionary *hdrSyms = @{
        @"t3" : @"bubble.left.and.bubble.right.fill",
        @"claude" : @"sun.max.fill",
        @"codex" : @"terminal.fill",
        @"pi" : @"command",
        @"agy" : @"paperplane.fill",
        @"manual" : @"doc.on.doc.fill",
        @"gemini" : @"sparkles"
    };
    agentIconBadge(v, key, agent[@"app"], hdrSyms[key] ?: @"dot.radiowaves.left.and.right",
                   NSMakeRect(pad, 30, 32, 32));
    NSTextField *hdrTitle =
        caption(v, agent[@"name"], NSMakeRect(pad + 42, 26, W - pad * 2 - 300, 26), 20, YES);
    hdrTitle.font = [NSFont systemFontOfSize:20 weight:NSFontWeightBold];
    caption(v,
            [NSString stringWithFormat:L(@"当前接收者 · %@", @"Active receiver · %@"),
                                       self.label ?: L(@"未连接", @"Not linked")],
            NSMakeRect(pad + 42, 52, W - pad * 2 - 60, 17), 12, NO);

    CGFloat footY = H - 64;
    ARDynamicBox *footBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, footY, W, 64)];
    footBar.flippedCoords = YES;
    footBar.bgColor = arCardBg();
    [v addSubview:footBar];
    hairline(footBar, 0, 0, W);
    self.notice = caption(footBar, @"", NSMakeRect(pad, 22, W - pad * 2 - 148, 20), 12.5, NO);
    ARActionButton *connBtn =
        actionBtn(footBar, L(@"设为接收者", @"Set Receiver"),
                  NSMakeRect(W - pad - 132, 16, 132, 32), self, @selector(bindClient:),
                  ARBtnPrimary, @"checkmark.circle.fill");
    connBtn.cornerRadius = 8.5;
    self.connect = connBtn;
    self.connect.keyEquivalent = @"\r";
    self.connect.enabled = NO;

    if (getenv("AR_MANUAL_ONLY")) {
        self.notice.stringValue = L(@"本次以仅复制模式启动", @"Running in copy-only mode");
        return;
    }
    if (manual || online) {
        ARCardView *infoCard = cardBox(v, NSMakeRect(pad, 92, W - pad * 2, manual ? 186 : 128));
        caption(infoCard,
                manual ? L(@"复制到剪贴板（结构化 Markdown / 图片）",
                           @"Copy to Clipboard (Structured Markdown / Image)")
                       : L(@"在原对话中接收一批批注", @"Receive One Batch in Live Chat"),
                NSMakeRect(20, 20, W - pad * 2 - 40, 22), 15, YES);
        caption(infoCard,
                manual ? L(@"发送时自动复制含截图路径、像素尺寸、元素层级与脱敏 OCR 的 Markdown；批注窗按 ⌘⇧C 也可直接复制带标注图片。",
                           @"Copies Markdown with crop paths, pixel sizes, breadcrumbs & redacted OCR; press ⌘⇧C in Compose to copy the annotated image.")
                       : L(@"此连接仅在对方等待期间有效，超时后请在原对话重新执行 listen。",
                           @"Active only while the chat listener is waiting. Run listen again after timeout."),
                NSMakeRect(20, 50, W - pad * 2 - 40, 34), 12.5, NO)
            .maximumNumberOfLines = 2;
        if ([agent[@"mode"] length]) {
            pillBadge(infoCard, agent[@"mode"], NSMakeRect(20, 92, 240, 22), arAgentTint(key),
                      [arAgentTint(key) colorWithAlphaComponent:0.12]);
        }
        if (manual) {
            hairline(infoCard, 20, 128, W - pad * 2 - 40);
            caption(infoCard,
                    L(@"想让 Cursor / Windsurf / Claude Code 原对话直收？复制下面这句发给它：",
                      @"Want live delivery inside Cursor, Windsurf, or Claude Code? Paste this prompt:"),
                    NSMakeRect(20, 144, W - pad * 2 - 208, 18), 12, NO);
            ARActionButton *lp = actionBtn(
                infoCard, L(@"复制实时监听指令", @"Copy Listen Prompt"),
                NSMakeRect(W - pad * 2 - 178, 140, 158, 28), self,
                @selector(copyLiveListenPrompt:), ARBtnTint, @"dot.radiowaves.left.and.right");
            lp.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        }
        self.connect.enabled = YES;
        return;
    }
    CGFloat rightX = W - pad;
    if (![key isEqual:@"t3"]) {
        rightX -= 98;
        actionBtn(v, L(@"新对话", @"New Chat"), NSMakeRect(rightX, 31, 98, 28), self,
                  @selector(newClientSession:), ARBtnSecondary, @"plus");
    }
    if ([key isEqual:@"gemini"]) {
        rightX -= 108;
        actionBtn(v, L(@"指定会话", @"Session ID"), NSMakeRect(rightX, 31, 100, 28), self,
                  @selector(geminiSession:), ARBtnSecondary, @"number");
    }
    if ([@[ @"claude", @"codex", @"cursor", @"gemini", @"windsurf", @"opencode" ] containsObject:key]) {
        BOOL connected = [self.integrations[key] boolValue];
        NSString *btnTxt = self.integratingAgent
                               ? L(@"处理中…", @"Working…")
                               : (connected ? L(@"断开 MCP", @"Disconnect")
                                            : L(@"接入 MCP", @"Connect MCP"));
        CGFloat mw = arUseEnglish() ? 116 : 104;
        rightX -= (mw + 8);
        ARActionButton *mcpBtn =
            actionBtn(v, btnTxt, NSMakeRect(rightX, 31, mw, 28), self,
                      @selector(toggleAgentIntegration:),
                      connected ? ARBtnSecondary : ARBtnTint,
                      connected ? @"link.badge.minus" : @"link.badge.plus");
        mcpBtn.enabled = !self.integratingAgent;
        CGFloat bw2 = arUseEnglish() ? 78 : 74;
        rightX -= (bw2 + 8);
        pillBadge(v, connected ? L(@"MCP 已接入", @"MCP Ready") : L(@"未接入", @"No MCP"),
                  NSMakeRect(rightX, 35, bw2, 20),
                  connected ? NSColor.systemGreenColor : NSColor.secondaryLabelColor,
                  connected ? [NSColor.systemGreenColor colorWithAlphaComponent:0.14]
                            : arSubtleSurface());
    }

    CGFloat searchY = 84;
    BOOL hasScreenPerm = CGPreflightScreenCaptureAccess();
    BOOL hasAxPerm = AXIsProcessTrusted();
    if ((!hasScreenPerm || !hasAxPerm) && !getenv("AR_HIDE_PERM_BANNER")) {
        ARDynamicBox *permBar =
            [[ARDynamicBox alloc] initWithFrame:NSMakeRect(pad, 84, W - pad * 2, 38)];
        permBar.flippedCoords = YES;
        permBar.cornerRadius = 10;
        permBar.borderWidth = 1.0;
        permBar.bgColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.11];
        permBar.borderColor = [NSColor.systemOrangeColor colorWithAlphaComponent:0.32];
        [v addSubview:permBar];
        NSString *missingText =
            (!hasScreenPerm && !hasAxPerm)
                ? L(@"首次使用需开启「屏幕录制」与「辅助功能」权限",
                    @"Grant Screen Recording & Accessibility to enable capture & hover-snap")
                : (!hasScreenPerm
                       ? L(@"需要开启「屏幕录制」权限才能截图与录屏",
                           @"Grant Screen Recording permission to capture & record")
                       : L(@"开启「辅助功能」权限后即可悬停吸附元素并读取网址",
                           @"Grant Accessibility permission for element hover-snap & URL capture"));
        NSTextField *pm =
            caption(permBar, missingText, NSMakeRect(12, 10, W - pad * 2 - 156, 18), 12, YES);
        pm.textColor = NSColor.labelColor;
        ARActionButton *goPerm = actionBtn(
            permBar,
            !hasScreenPerm ? L(@"开启录屏权限", @"Grant Screen")
                           : L(@"开启辅助功能", @"Grant Access"),
            NSMakeRect(W - pad * 2 - 134, 6, 124, 26), self,
            !hasScreenPerm ? @selector(openScreenSettings:) : @selector(access:), ARBtnSecondary,
            @"arrow.up.forward.square");
        goPerm.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        searchY = 132;
    }

    CGFloat folderW = 138;
    ARSearchBar *sb =
        [[ARSearchBar alloc] initWithFrame:NSMakeRect(pad, searchY, W - pad * 2 - folderW - 10, 34)];
    sb.field.placeholderString =
        L(@"搜索对话、项目、分支或编号", @"Search chats, projects, branches, or IDs");
    sb.field.stringValue = searchText ?: @"";
    sb.field.delegate = self;
    [sb syncAccessories];
    [v addSubview:sb];
    self.searchBar = sb;
    self.search = sb.field;
    ARActionButton *fb = actionBtn(
        v,
        self.folder ? [L(@"清除 · ", @"Clear · ") stringByAppendingString:self.folder.lastPathComponent]
                    : L(@"筛选项目", @"Project"),
        NSMakeRect(W - pad - folderW, searchY + 1, folderW, 32), self, @selector(filterFolder:),
        ARBtnSecondary, @"folder");
    fb.cornerRadius = 9.0;
    fb.toolTip = self.folder ?: L(@"按项目筛选", @"Filter by project folder");
    self.folderButton = fb;

    CGFloat listTop = searchY + 46;
    CGFloat listH = MAX(140, footY - listTop - 10);
    self.conversations = scroller(v, NSMakeRect(pad, listTop, W - pad * 2, listH));
    if (reload) {
        self.notice.stringValue = @"正在读取最近对话…";
        [self loadSessions];
    } else {
        self.connect.enabled = self.chosen != nil;
        [self drawSessions];
    }
}
- (void)loadSessions {
    self.chosen = nil;
    self.connect.enabled = NO;
    self.sessionPageLimit = 40;
    NSString *agentKey = self.selectedAgent[@"id"] ?: @"";
    NSString *cacheKey =
        [NSString stringWithFormat:@"%@::%@", agentKey, self.folder ?: @""];
    NSArray *cached = self.sessionMemCache[cacheKey];
    self.folderButton.title =
        self.folder ? [L(@"清除 · ", @"Clear · ") stringByAppendingString:self.folder.lastPathComponent]
                    : L(@"筛选项目", @"Project");
    self.folderButton.toolTip = self.folder ?: L(@"按项目筛选", @"Filter by project folder");
    self.notice.textColor = NSColor.secondaryLabelColor;
    if (cached.count) {
        // 0 ms instant display from memory cache while silently revalidating over 1.5 ms RPC
        self.sessions = cached;
        [self updateSessionNoticeWithMatchCount:cached.count];
        [self drawSessions];
    } else {
        self.sessions = @[];
        self.conversations.documentView.subviews = @[];
        self.notice.stringValue = L(@"正在读取最近对话…", @"Loading recent chats…");
    }
    [self clientRequest:@{
        @"client" : @"sessions",
        @"agent" : agentKey,
        @"folder" : self.folder ?: @""
    }
                   done:^(NSDictionary *reply) {
                     NSArray *fresh = reply[@"sessions"] ?: @[];
                     self.sessionMemCache[cacheKey] = fresh;
                     if (!sessionsListChanged(self.sessions, fresh) && cached.count) {
                         [self ensureLiveSessionsTimer];
                         return;
                     }
                     self.sessions = fresh;
                     [self updateSessionNoticeWithMatchCount:self.sessions.count];
                     [self drawSessions];
                     [self ensureLiveSessionsTimer];
                   }];
}
- (void)updateSessionNoticeWithMatchCount:(NSUInteger)count {
    NSString *modeStr = [self.selectedAgent[@"id"] isEqual:@"agy"]
                            ? @"T3 与独立 agy"
                            : (self.selectedAgent[@"mode"] ?: @"对话列表");
    self.notice.textColor = NSColor.secondaryLabelColor;
    self.notice.stringValue =
        [NSString stringWithFormat:@"%@ · %lu 个对话 · 双击可直接绑定", modeStr, (unsigned long)count];
}
- (void)controlTextDidBeginEditing:(NSNotification *)note {
    if (note.object == self.search && self.searchBar) {
        self.searchBar.focused = YES;
        [self.searchBar setNeedsDisplay:YES];
    } else if (note.object == self.historySearch && self.historySearchBar) {
        self.historySearchBar.focused = YES;
        [self.historySearchBar setNeedsDisplay:YES];
    }
}
- (void)controlTextDidEndEditing:(NSNotification *)note {
    if (note.object == self.search && self.searchBar) {
        self.searchBar.focused = NO;
        [self.searchBar setNeedsDisplay:YES];
    } else if (note.object == self.historySearch && self.historySearchBar) {
        self.historySearchBar.focused = NO;
        [self.historySearchBar setNeedsDisplay:YES];
    }
}
- (void)controlTextDidChange:(NSNotification *)note {
    if (note.object == self.activeField && self.composeValLabel) {
        self.composeValLabel.stringValue = @"";
        return;
    }
    if (!self.binding && note.object == self.search) {
        [self.searchBar syncAccessories];
        self.chosen = nil;
        self.connect.enabled = NO;
        [self drawSessions];
    } else if (note.object == self.historySearch) {
        [self.historySearchBar syncAccessories];
        [self drawHistoryListRows];
    }
}
- (void)togglePinSession:(NSButton *)sender {
    NSString *pinKey = sender.identifier;
    if (!pinKey.length)
        return;
    arTogglePinnedSession(pinKey);
    arHaptic(NSHapticFeedbackPatternAlignment);
    [self drawSessions];
}
- (void)drawSessions {
    if (!self.conversations)
        return;
    NSView *doc = self.conversations.documentView;
    CGFloat listW = self.conversations.bounds.size.width;
    CGFloat rowW = listW;
    doc.subviews = @[];
    NSString *q = self.search.stringValue ?: @"";
    NSFont *monoChipFont = [NSFont monospacedSystemFontOfSize:10.5 weight:NSFontWeightMedium];
    NSFont *tagChipFont = [NSFont systemFontOfSize:10.5 weight:NSFontWeightMedium];

    // Partition into pinned first, then unpinned (preserving recency within each bucket)
    NSMutableArray<NSDictionary *> *pinnedList = [NSMutableArray array];
    NSMutableArray<NSDictionary *> *regularList = [NSMutableArray array];
    NSInteger rawIdx = 0;
    for (NSDictionary *item in self.sessions) {
        NSInteger origTag = rawIdx++;
        BOOL hosted = [item[@"source"] isEqual:@"t3"];
        NSString *route = hosted ? @"t3" : self.selectedAgent[@"id"];
        NSString *provider = item[@"provider"] ?: @"";
        NSString *branch = item[@"branch"] ?: @"";
        NSString *host = item[@"host"] ?: @"";
        NSString *text = [NSString stringWithFormat:@"%@ %@ %@ %@ %@ %@ %@", item[@"title"] ?: @"",
                                                    item[@"project"] ?: @"", item[@"id"] ?: @"",
                                                    route, provider, branch, host];
        if (q.length && ![text localizedCaseInsensitiveContainsString:q])
            continue;
        NSString *pinKey = [NSString stringWithFormat:@"%@::%@", route ?: @"", item[@"id"] ?: @""];
        NSDictionary *entry = @{@"item" : item, @"tag" : @(origTag), @"pinKey" : pinKey, @"text" : text};
        if (arIsSessionPinned(pinKey))
            [pinnedList addObject:entry];
        else
            [regularList addObject:entry];
    }
    NSArray<NSDictionary *> *ordered = [pinnedList arrayByAddingObjectsFromArray:regularList];
    NSUInteger pageCap = self.sessionPageLimit > 0 ? self.sessionPageLimit : 40;
    NSUInteger renderCount = MIN(ordered.count, pageCap);
    NSMutableArray<NSDictionary *> *visibleItems =
        [NSMutableArray arrayWithCapacity:renderCount];
    for (NSUInteger oi = 0; oi < renderCount; oi++)
        [visibleItems addObject:ordered[oi][@"item"]];
    NSInteger n = 0;
    for (NSUInteger oi = 0; oi < renderCount; oi++) {
        NSDictionary *wrap = ordered[oi];
        NSDictionary *item = wrap[@"item"];
        NSInteger tag = [wrap[@"tag"] integerValue];
        NSString *pinKey = wrap[@"pinKey"];
        NSString *text = wrap[@"text"];
        BOOL hosted = [item[@"source"] isEqual:@"t3"];
        NSString *route = hosted ? @"t3" : self.selectedAgent[@"id"];
        NSString *provider = item[@"provider"] ?: @"";
        NSString *branch = item[@"branch"] ?: @"";
        NSString *host = item[@"host"] ?: @"";
        BOOL isLive = [item[@"live_tty"] length] > 0;
        BOOL active = [self.activeAgent isEqual:route] && [self.activeSession isEqual:item[@"id"]];
        BOOL chosenRow = [self.chosen isEqual:item];
        BOOL isPinned = arIsSessionPinned(pinKey);
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 74, rowW, 66), self, @selector(selectSession:),
                             tag, chosenRow, item[@"title"]);
        r.cardStyle = YES;
        r.doubleAction = @selector(bindClient:);

        NSString *timeStr = isLive ? @"" : relativeTimeText([item[@"updated_at"] doubleValue]);
        CGFloat rightReserve = (active ? 88 : (isLive ? 88 : (timeStr.length ? 98 : 20))) + 26 +
                               (active ? 0 : 24);
        caption(r, item[@"title"] ?: L(@"未命名", @"Untitled"),
                NSMakeRect(15, 11, rowW - rightReserve - 18, 20), 13.5, YES);

        // Pin / Favorite star toggle on top-right
        CGFloat rx = rowW - 14;
        NSImageSymbolConfiguration *starCfg =
            [NSImageSymbolConfiguration configurationWithPointSize:11.5 weight:NSFontWeightMedium];
        NSButton *pinBtn = [[NSButton alloc] initWithFrame:NSMakeRect(rx - 20, 11, 20, 20)];
        pinBtn.bordered = NO;
        pinBtn.title = @"";
        pinBtn.image = [[NSImage imageWithSystemSymbolName:isPinned ? @"star.fill" : @"star"
                                  accessibilityDescription:nil]
            imageWithSymbolConfiguration:starCfg];
        pinBtn.contentTintColor =
            isPinned ? [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:1.0]
                     : NSColor.tertiaryLabelColor;
        pinBtn.identifier = pinKey;
        pinBtn.target = self;
        pinBtn.action = @selector(togglePinSession:);
        pinBtn.toolTip = isPinned ? L(@"取消置顶", @"Unpin chat") : L(@"置顶常用对话", @"Pin chat to top");
        [r addSubview:pinBtn];
        rx -= 24;

        if (active) {
            ARPillView *actPill =
                pillBadge(r, L(@"● 使用中", @"● Active"), NSMakeRect(rx - 64, 11, 64, 20),
                          NSColor.systemGreenColor,
                          [NSColor.systemGreenColor colorWithAlphaComponent:0.13]);
            actPill.borderColor = [NSColor.systemGreenColor colorWithAlphaComponent:0.28];
        } else {
            NSImageSymbolConfiguration *cCfg =
                [NSImageSymbolConfiguration configurationWithPointSize:13.5
                                                                weight:NSFontWeightSemibold];
            NSImageView *chk = [NSImageView
                imageViewWithImage:[[NSImage imageWithSystemSymbolName:@"checkmark.circle.fill"
                                              accessibilityDescription:nil]
                                       imageWithSymbolConfiguration:cCfg]];
            chk.frame = NSMakeRect(rx - 16, 13, 16, 16);
            chk.contentTintColor = arAccentBlue();
            chk.tag = 901;
            chk.hidden = !chosenRow;
            [r addSubview:chk];
            if (isLive) {
                NSColor *liveGreen = [NSColor colorWithRed:0.063 green:0.682 blue:0.420 alpha:1.0];
                CGFloat lx = chosenRow ? (rx - 86) : (rx - 64);
                ARPillView *livePill =
                    pillBadge(r, L(@"● 运行中", @"● LIVE"), NSMakeRect(lx, 11, 64, 20),
                              liveGreen, [liveGreen colorWithAlphaComponent:0.13]);
                livePill.borderColor = [liveGreen colorWithAlphaComponent:0.30];
                livePill.identifier = @"rightMeta";
            } else if (timeStr.length) {
                CGFloat tx = chosenRow ? (rx - 104) : (rx - 80);
                NSTextField *tLbl = caption(r, timeStr, NSMakeRect(tx, 13.5, 80, 16), 11.5, NO);
                tLbl.font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightRegular];
                tLbl.textColor = NSColor.tertiaryLabelColor;
                tLbl.alignment = NSTextAlignmentRight;
                tLbl.identifier = @"rightMeta";
            }
        }

        // Structured inline metadata chips (monospace ID + tinted branch/host + project path)
        CGFloat mx = 15;
        CGFloat chipY = 36;
        NSString *sid = item[@"id"] ?: @"";
        NSString *shortID =
            [sid hasPrefix:@"live-tty:"]
                ? [sid substringFromIndex:9].lastPathComponent
                : [sid substringFromIndex:sid.length > 8 ? sid.length - 8 : 0];
        if (shortID.length) {
            CGFloat idW = ceil([shortID sizeWithAttributes:@{NSFontAttributeName : monoChipFont}].width) + 12;
            ARPillView *idChip =
                pillBadge(r, shortID, NSMakeRect(mx, chipY, idW, 19), NSColor.secondaryLabelColor,
                          arSubtleSurface());
            idChip.font = monoChipFont;
            idChip.radius = 5.5;
            idChip.borderColor = arCardBorder();
            mx += idW + 6;
        }
        if (host.length && mx < rowW - 140) {
            CGFloat hw = MIN(150, ceil([host sizeWithAttributes:@{NSFontAttributeName : tagChipFont}].width) + 38);
            NSColor *hTint = [NSColor colorWithRed:0.055 green:0.588 blue:0.463 alpha:1.0];
            ARPillView *hChip = pillBadge(r, host, NSMakeRect(mx, chipY, hw, 19), hTint,
                                          [hTint colorWithAlphaComponent:0.12]);
            hChip.symbolName = @"terminal.fill";
            hChip.font = tagChipFont;
            hChip.radius = 5.5;
            hChip.borderColor = [hTint colorWithAlphaComponent:0.26];
            mx += hw + 6;
        } else if (branch.length && mx < rowW - 140) {
            CGFloat bw = MIN(160, ceil([branch sizeWithAttributes:@{NSFontAttributeName : tagChipFont}].width) + 32);
            NSColor *bTint = arBranchIndigo();
            ARPillView *bChip = pillBadge(r, branch, NSMakeRect(mx, chipY, bw, 19), bTint,
                                          [bTint colorWithAlphaComponent:0.12]);
            bChip.symbolName = @"arrow.triangle.branch";
            bChip.font = tagChipFont;
            bChip.radius = 5.5;
            bChip.borderColor = [bTint colorWithAlphaComponent:0.24];
            mx += bw + 6;
        }
        if (hosted && mx < rowW - 120) {
            NSString *provTag = provider.length ? [NSString stringWithFormat:@"T3 · %@", provider] : @"T3";
            if ([item[@"settled"] boolValue])
                provTag = [provTag stringByAppendingString:L(@" · 已结束", @" · Settled")];
            CGFloat pw = MIN(150, ceil([provTag sizeWithAttributes:@{NSFontAttributeName : tagChipFont}].width) + 14);
            ARPillView *pChip = pillBadge(r, provTag, NSMakeRect(mx, chipY, pw, 19),
                                          arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.10]);
            pChip.font = tagChipFont;
            pChip.radius = 5.5;
            mx += pw + 6;
        }
        NSString *rawProj = item[@"project"] ?: @"";
        NSString *tail = [route isEqual:@"agy"]
                             ? L(@"独立 agy · 发送前选目录", @"Standalone agy")
                             : (rawProj.length ? [rawProj stringByAbbreviatingWithTildeInPath] : @"");
        if (tail.length && mx < rowW - 36) {
            NSTextField *projLbl = caption(r, tail, NSMakeRect(mx + 2, chipY + 1, rowW - mx - 18, 17),
                                           11.5, NO);
            projLbl.textColor = NSColor.secondaryLabelColor;
        }
        r.toolTip = text;
        n++;
    }
    self.filteredSessions = visibleItems;
    CGFloat extraH = 6;
    if (ordered.count > renderCount) {
        NSUInteger rem = ordered.count - renderCount;
        ARActionButton *moreBtn = actionBtn(
            doc,
            [NSString stringWithFormat:L(@"显示更多对话 (剩余 %lu 条)", @"Show More (%lu remaining)"),
                                       (unsigned long)rem],
            NSMakeRect((rowW - 210) * 0.5, n * 74 + 6, 210, 30), self,
            @selector(showMoreSessions:), ARBtnSecondary, @"chevron.down");
        moreBtn.cornerRadius = 8;
        extraH = 48;
    }
    doc.frame = NSMakeRect(0, 0, listW, MAX(self.conversations.bounds.size.height, n * 74 + extraH));
    if (!self.chosen)
        [self updateSessionNoticeWithMatchCount:ordered.count];
    if (!n)
        caption(doc,
                q.length ? L(@"没有匹配的对话", @"No matching chats")
                         : L(@"没有可用对话，请切换项目或选择其他 Agent。",
                             @"No available chats. Try another project or agent."),
                NSMakeRect(12, 36, rowW - 24, 24), 13.5, NO);
}
- (void)copyLiveListenPrompt:(NSButton *)sender {
    NSString *prompt = L(@"请运行 `agentreview listen --name 当前项目 --wait 180`（或调用 `review_listen`）等待接收我的屏幕批注并直接按意见修改。",
                         @"Please run `agentreview listen --name MyProject --wait 180` (or call `review_listen`) and wait for my visual annotations.");
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:prompt forType:NSPasteboardTypeString];
    arHaptic(NSHapticFeedbackPatternGeneric);
    NSString *prev = sender.title;
    sender.title = L(@"已复制指令 ✓", @"Copied ✓");
    [sender setNeedsDisplay:YES];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1.6 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      sender.title = prev;
      [sender setNeedsDisplay:YES];
    });
}
- (void)showMoreSessions:(id)sender {
    self.sessionPageLimit = (self.sessionPageLimit > 0 ? self.sessionPageLimit : 40) + 60;
    [self drawSessions];
}
- (void)selectSession:(NSButton *)sender {
    if (self.binding || sender.tag < 0 || sender.tag >= (NSInteger)self.sessions.count)
        return;
    self.chosen = self.sessions[sender.tag];
    self.connect.enabled = YES;
    self.notice.textColor = NSColor.secondaryLabelColor;
    self.notice.stringValue = [self.chosen[@"settled"] boolValue]
                                  ? @"发送后将继续这条已结束的 T3 对话"
                                  : (self.chosen[@"title"] ?: @"");
    // O(1) in-place row selection update (0.05ms vs 220ms full 172-row teardown/rebuild)
    NSView *doc = self.conversations.documentView;
    BOOL matched = NO;
    for (NSView *sub in doc.subviews) {
        if (![sub isKindOfClass:ARRow.class])
            continue;
        ARRow *row = (ARRow *)sub;
        BOOL sel = (row.tag == sender.tag);
        if (sel)
            matched = YES;
        if (row.selectedRow != sel) {
            row.selectedRow = sel;
            NSView *chk = [row viewWithTag:901];
            NSView *tLbl = nil;
            for (NSView *sv in row.subviews) {
                if ([sv.identifier isEqual:@"rightMeta"]) {
                    tLbl = sv;
                    break;
                }
            }
            if (chk)
                chk.hidden = !sel;
            if (tLbl && chk) {
                NSRect tf = tLbl.frame;
                CGFloat rx = row.bounds.size.width - 38;
                tf.origin.x = sel ? (rx - 22 - tf.size.width) : (rx - tf.size.width);
                tLbl.frame = tf;
            }
            [row setNeedsDisplay:YES];
        }
    }
    if (!matched)
        [self drawSessions];
}
- (NSString *)chooseProject {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.canChooseDirectories = YES;
    panel.canChooseFiles = NO;
    panel.prompt = @"选择项目";
    panel.message = @"选择允许 Agent 操作的项目目录";
    return [panel runModal] == NSModalResponseOK ? panel.URL.path : nil;
}
- (void)filterFolder:(id)sender {
    if (self.binding)
        return;
    NSString *path = self.folder ? nil : [self chooseProject];
    if (!path && !self.folder)
        return;
    self.folder = path;
    self.search.stringValue = @"";
    [self.searchBar syncAccessories];
    [self loadSessions];
}
- (void)geminiSession:(id)sender {
    if (self.binding)
        return;
    NSAlert *a = [NSAlert new];
    a.messageText = @"接收批注的 Gemini 会话";
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 342, 25)];
    field.placeholderString = @"会话 ID";
    a.accessoryView = field;
    a.window.initialFirstResponder = field;
    [a addButtonWithTitle:@"选择工作目录"];
    [a addButtonWithTitle:@"取消"];
    if ([a runModal] != NSAlertFirstButtonReturn)
        return;
    NSString *sid = [field.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (!sid.length || [sid.lowercaseString isEqual:@"latest"]) {
        self.notice.stringValue = @"请提供具体会话的编号";
        return;
    }
    NSString *folder = [self chooseProject];
    if (folder)
        [self applyReceiver:folder session:sid];
}
- (void)newClientSession:(id)sender {
    if (self.binding)
        return;
    NSString *folder = [self chooseProject];
    if (folder)
        [self applyReceiver:folder session:@""];
}
- (void)bindClient:(id)sender {
    if (self.binding || !self.connect.enabled)
        return;
    NSString *folder = self.chosen[@"project"] ?: @"";
    if ([self.selectedAgent[@"id"] isEqual:@"agy"] && ![self.chosen[@"source"] isEqual:@"t3"]) {
        folder = self.folder ?: [self chooseProject];
        if (!folder)
            return;
    }
    [self applyReceiver:folder session:self.chosen[@"id"] ?: @""];
}
- (void)applyReceiver:(NSString *)folder session:(NSString *)session {
    if (self.sending || self.busy || self.recSession || getenv("AR_MANUAL_ONLY"))
        return;
    if (self.queue.count) {
        NSAlert *a = [NSAlert new];
        a.messageText =
            [NSString stringWithFormat:@"将 %lu 条待发批注一起切换到 %@？",
                                       (unsigned long)self.queue.count, self.selectedAgent[@"name"]];
        a.informativeText = @"确认后只切换接收者，仍需手动发送。";
        [a addButtonWithTitle:@"切换"];
        [a addButtonWithTitle:@"取消"];
        if ([a runModal] != NSAlertFirstButtonReturn)
            return;
    }
    self.loadID++;
    self.binding = YES;
    self.search.enabled = NO;
    self.connect.enabled = NO;
    self.notice.stringValue = @"正在连接…";
    self.notice.textColor = NSColor.secondaryLabelColor;
    BOOL hosted =
        session.length && [self.chosen[@"id"] isEqual:session] && [self.chosen[@"source"] isEqual:@"t3"];
    NSString *route = hosted ? @"t3" : self.selectedAgent[@"id"];
    NSDictionary *payload =
        @{@"client" : @"bind", @"agent" : route, @"folder" : folder, @"session" : session};
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:payload];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.binding = NO;
        self.search.enabled = YES;
        self.connect.enabled = self.chosen != nil || [self.selectedAgent[@"id"] isEqual:@"manual"] ||
                               [self.selectedAgent[@"id"] hasPrefix:@"online:"];
        if (!reply[@"target"]) {
            self.notice.stringValue = reply[@"error"] ?: @"连接失败，请重试";
            self.notice.textColor = NSColor.systemRedColor;
            return;
        }
        self.target = reply[@"target"];
        self.label = reply[@"label"];
        if (self.target.length && self.label.length)
            arRecordRecentReceiver(self.target, self.label, route, session, folder);
        arHaptic(NSHapticFeedbackPatternGeneric);
        for (NSMutableDictionary *entry in self.queue)
            entry[@"target"] = self.target;
        [self saveQueueToDisk];
        [self updateLabel];
        self.activeAgent = route;
        self.activeSession = session;
        [self displayAgent:self.selectedAgent];
        self.notice.textColor = NSColor.systemGreenColor;
        self.notice.stringValue =
            L(@"已切换 · 现在可以关闭窗口并批注", @"Receiver updated · Ready to annotate");
      });
    });
}
- (void)showHistory:(id)sender {
    if (self.binding)
        return;
    self.loadID++;
    [self stopLiveSessionsTimer];
    self.showingSettings = NO;
    self.showingHistory = YES;
    self.selectedHistoryIndex = -1;
    [self drawSidebar];
    if (self.historyItems.count) {
        // 0 ms instant render of cached history while refreshing silently over warm RPC
        [self drawHistory];
    } else {
        NSView *v = self.detail;
        CGFloat W = v.bounds.size.width;
        v.subviews = @[];
        caption(v, L(@"最近发送", @"History"), NSMakeRect(28, 26, 300, 30), 20, YES);
        self.notice = caption(v, L(@"正在加载最近批注记录…", @"Loading recent batches…"),
                              NSMakeRect(28, 60, W - 56, 20), 13, NO);
    }
    [self clientRequest:@{@"client" : @"history", @"limit" : @30}
                   done:^(NSDictionary *reply) {
                     NSArray *fresh = reply[@"items"] ?: @[];
                     if (self.historyItems.count && [self.historyItems isEqualToArray:fresh] &&
                         self.selectedHistoryIndex < 0)
                         return;
                     NSString *openID =
                         (self.selectedHistoryIndex >= 0 &&
                          self.selectedHistoryIndex < (NSInteger)self.historyItems.count)
                             ? (self.historyItems[self.selectedHistoryIndex][@"id"] ?: @"")
                             : @"";
                     self.historyItems = fresh;
                     if (openID.length) {
                         NSInteger matchedIdx = -1;
                         for (NSUInteger i = 0; i < fresh.count; i++) {
                             if ([(fresh[i][@"id"] ?: @"") isEqualToString:openID]) {
                                 matchedIdx = (NSInteger)i;
                                 break;
                             }
                         }
                         self.selectedHistoryIndex = matchedIdx;
                     }
                     [self drawHistory];
                   }];
}
- (void)openHistoryDetail:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    self.selectedHistoryIndex = sender.tag;
    [self drawHistory];
}
- (void)backToHistoryList:(id)sender {
    self.selectedHistoryIndex = -1;
    [self drawHistory];
}
- (void)openHistoryFile:(NSButton *)sender {
    NSString *path = sender.identifier;
    if (path.length && [NSFileManager.defaultManager isReadableFileAtPath:path])
        [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:path]];
}
- (void)revealHistoryFile:(NSButton *)sender {
    NSString *path = sender.identifier;
    if (path.length && [NSFileManager.defaultManager fileExistsAtPath:path])
        [NSWorkspace.sharedWorkspace
            activateFileViewerSelectingURLs:@[ [NSURL fileURLWithPath:path] ]];
}
- (void)drawHistoryDetail:(NSDictionary *)item index:(NSInteger)idx {
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width, H = v.bounds.size.height, pad = 28;
    v.subviews = @[];

    actionBtn(v, L(@"返回", @"Back"), NSMakeRect(pad, 30, 74, 30), self,
              @selector(backToHistoryList:), ARBtnSecondary, @"chevron.left");

    CGFloat btnRight = W - pad;
    ARActionButton *cpBtn =
        actionBtn(v, L(@"复制 MD", @"Copy MD"),
                  NSMakeRect(btnRight - 96, 30, 96, 30), self, @selector(copyHistoryRow:),
                  ARBtnPrimary, @"doc.on.doc");
    cpBtn.tag = idx;
    cpBtn.identifier = @"copyBtn";
    btnRight -= 104;

    if ([item[@"can_verify"] boolValue]) {
        ARActionButton *verBtn =
            actionBtn(v, L(@"验收对比", @"Verify"),
                      NSMakeRect(btnRight - 92, 30, 92, 30), self, @selector(verifyHistoryRow:),
                      ARBtnSecondary, @"slider.horizontal.below.rectangle");
        verBtn.tag = idx;
        verBtn.toolTip = L(@"重拍原区域并与修改前做 Before/After 像素对比",
                           @"Recapture region and run Before/After pixel-diff verification");
        btnRight -= 100;
    }

    BOOL hasTarget = self.target.length > 0;
    ARActionButton *resendBtn =
        actionBtn(v, L(@"重发", @"Resend"),
                  NSMakeRect(btnRight - 78, 30, 78, 30), self, @selector(resendHistoryRow:),
                  ARBtnTint, @"paperplane.fill");
    resendBtn.tag = idx;
    resendBtn.enabled = hasTarget;
    resendBtn.toolTip = hasTarget
                            ? [NSString stringWithFormat:L(@"重新发给 %@", @"Resend to %@"),
                                                         self.label ?: @""]
                            : L(@"先绑定接收者后再重发", @"Select an active receiver first");
    btnRight -= 86;

    ARActionButton *delBtn =
        actionBtn(v, @"", NSMakeRect(btnRight - 32, 30, 32, 30), self, @selector(deleteHistoryRow:),
                  ARBtnDanger, @"trash");
    delBtn.tag = idx;
    delBtn.toolTip = L(@"删除这条历史记录", @"Delete this history item");
    btnRight -= 40;

    NSString *title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
    CGFloat titleX = pad + 84;
    NSTextField *dtTitle =
        caption(v, title, NSMakeRect(titleX, 31, MAX(80, btnRight - titleX - 4), 26), 18, YES);
    dtTitle.font = [NSFont systemFontOfSize:18 weight:NSFontWeightBold];

    NSMutableArray *meta = [NSMutableArray array];
    if ([item[@"agent"] length])
        [meta addObject:item[@"agent"]];
    NSInteger shots = [item[@"shot_count"] integerValue];
    NSInteger recs = [item[@"rec_count"] integerValue];
    if (shots > 0)
        [meta addObject:[NSString stringWithFormat:L(@"%ld 张截图", @"%ld screenshot(s)"),
                                                   (long)shots]];
    if (recs > 0)
        [meta addObject:[NSString stringWithFormat:L(@"%ld 段录屏", @"%ld recording(s)"),
                                                   (long)recs]];
    NSDictionary *verInfo =
        [item[@"verification"] isKindOfClass:NSDictionary.class] ? item[@"verification"] : nil;
    if (verInfo) {
        NSString *vStr = [verInfo[@"accepted"] boolValue]
                             ? [NSString stringWithFormat:L(@"✓ 已验收 · 变更 %.1f%%",
                                                            @"✓ Verified · %.1f%% diff"),
                                                          [verInfo[@"changed_pct"] doubleValue]]
                             : [NSString stringWithFormat:L(@"最近对比 %.1f%%", @"Last diff %.1f%%"),
                                                          [verInfo[@"changed_pct"] doubleValue]];
        [meta addObject:vStr];
    }
    NSString *tStr = relativeTimeText([item[@"created"] doubleValue]);
    if (tStr.length)
        [meta addObject:tStr];
    caption(v, [meta componentsJoinedByString:@" · "], NSMakeRect(pad, 65, W - pad * 2, 17),
            12, NO);

    CGFloat listH = MAX(160, H - 104);
    NSScrollView *scroll = scroller(v, NSMakeRect(pad, 92, W - pad * 2, listH));
    NSView *doc = scroll.documentView;
    CGFloat cardW = W - pad * 2;
    CGFloat y = 4;

    NSArray *entries = [item[@"entries"] isKindOfClass:NSArray.class] ? item[@"entries"] : @[];
    NSInteger num = 1;
    for (NSDictionary *entry in entries) {
        BOOL isRec = [entry[@"type"] isEqual:@"recording"];
        NSString *noteText = entry[@"text"] ?: @"";
        NSString *ctx = entry[@"context"] ?: @"";
        NSString *ocr = entry[@"ocr_text"] ?: @"";
        NSString *cropPath = entry[@"crop_path"] ?: @"";
        NSString *videoPath = entry[@"video_path"] ?: @"";
        NSArray *kfs =
            [entry[@"keyframe_paths"] isKindOfClass:NSArray.class] ? entry[@"keyframe_paths"] : @[];
        NSInteger durMs = [entry[@"duration_ms"] integerValue];

        CGFloat cy = 12;
        CGFloat headerH = 26;
        cy += headerH + 6;
        BOOL hasCropImg = !isRec && cropPath.length &&
                          [NSFileManager.defaultManager isReadableFileAtPath:cropPath];
        BOOL hasKfs = isRec && kfs.count > 0;
        CGFloat mediaH = hasCropImg ? 188 : (hasKfs ? 96 : 0);
        if (mediaH > 0)
            cy += mediaH + 10;

        NSDictionary *noteAttrs = @{NSFontAttributeName : [NSFont systemFontOfSize:13]};
        CGFloat textW = cardW - 28;
        NSString *displayNote = noteText.length ? noteText : L(@"（无文字说明）", @"(No note)");
        NSRect noteBounds =
            [displayNote boundingRectWithSize:NSMakeSize(textW, 400)
                                      options:NSStringDrawingUsesLineFragmentOrigin |
                                              NSStringDrawingUsesFontLeading
                                   attributes:noteAttrs];
        CGFloat noteH = MAX(20, ceil(noteBounds.size.height) + 4);
        cy += noteH + 8;
        if (ocr.length)
            cy += 22;
        cy += 8;

        ARCardView *card = [[ARCardView alloc] initWithFrame:NSMakeRect(0, y, cardW, cy)];
        card.cornerRadius = 12;

        CGFloat innerY = 12;
        NSString *kindBadge =
            isRec
                ? [NSString stringWithFormat:L(@"#%ld 录屏 · %lds", @"#%ld Video · %lds"),
                                             (long)num, (long)MAX(1, (durMs + 500) / 1000)]
                : [NSString stringWithFormat:L(@"#%ld 截图批注", @"#%ld Screenshot"), (long)num];
        ARPillView *kb = pillBadge(
            card, kindBadge, NSMakeRect(14, innerY + 2, isRec ? 116 : 92, 20),
            isRec ? NSColor.systemRedColor : arAccentBlue(),
            [(isRec ? NSColor.systemRedColor : arAccentBlue())
                colorWithAlphaComponent:0.13]);
        CGFloat ctxX = NSMaxX(kb.frame) + 10;
        CGFloat rightBtnX = cardW - 14;

        if (isRec && videoPath.length &&
            [NSFileManager.defaultManager isReadableFileAtPath:videoPath]) {
            ARActionButton *rev =
                actionBtn(card, L(@"访达", @"Finder"),
                          NSMakeRect(rightBtnX - 66, innerY - 1, 66, 24), self,
                          @selector(revealHistoryFile:), ARBtnSubtle, @"folder");
            rev.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
            rev.identifier = videoPath;
            rightBtnX -= 72;
            ARActionButton *play =
                actionBtn(card, L(@"播放视频", @"Play Video"),
                          NSMakeRect(rightBtnX - 96, innerY - 1, 96, 24), self,
                          @selector(openHistoryFile:), ARBtnPrimary, @"play.fill");
            play.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
            play.identifier = videoPath;
            rightBtnX -= 102;
        } else if (hasCropImg) {
            ARActionButton *rev =
                actionBtn(card, L(@"访达", @"Finder"),
                          NSMakeRect(rightBtnX - 66, innerY - 1, 66, 24), self,
                          @selector(revealHistoryFile:), ARBtnSubtle, @"folder");
            rev.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
            rev.identifier = cropPath;
            rightBtnX -= 72;
            ARActionButton *openImg =
                actionBtn(card, L(@"查看大图", @"Open"),
                          NSMakeRect(rightBtnX - 88, innerY - 1, 88, 24), self,
                          @selector(openHistoryFile:), ARBtnSecondary, @"arrow.up.left.and.arrow.down.right");
            openImg.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
            openImg.identifier = cropPath;
            rightBtnX -= 94;
        }
        if (ctx.length && rightBtnX > ctxX + 40) {
            caption(card, ctx, NSMakeRect(ctxX, innerY + 3, rightBtnX - ctxX - 6, 18), 11.5, NO);
        }
        innerY += headerH + 6;

        if (hasCropImg) {
            ARDynamicBox *imgWrap =
                [[ARDynamicBox alloc] initWithFrame:NSMakeRect(12, innerY, cardW - 24, mediaH)];
            imgWrap.cornerRadius = 8;
            imgWrap.bgColor = arStageBg();
            imgWrap.borderColor = arCardBorder();
            imgWrap.borderWidth = 0.8;
            imgWrap.wantsLayer = YES;
            imgWrap.layer.masksToBounds = YES;
            NSButton *imgBtn =
                [[NSButton alloc] initWithFrame:NSMakeRect(0, 0, cardW - 24, mediaH)];
            imgBtn.bordered = NO;
            imgBtn.title = @"";
            imgBtn.imageScaling = NSImageScaleProportionallyDown;
            imgBtn.target = self;
            imgBtn.action = @selector(openHistoryFile:);
            imgBtn.identifier = cropPath;
            imgBtn.toolTip = L(@"点击用系统预览打开原图", @"Click to open full-size image");
            [imgWrap addSubview:imgBtn];
            [card addSubview:imgWrap];
            __weak NSButton *weakImgBtn = imgBtn;
            arLoadThumbAsync(cropPath, 1080, ^(NSImage *img) {
              weakImgBtn.image = img;
            });
            innerY += mediaH + 10;
        } else if (hasKfs) {
            CGFloat kx = 12;
            NSUInteger maxKf = MIN(kfs.count, (NSUInteger)4);
            CGFloat kfW = floor((cardW - 24 - (maxKf - 1) * 8) / MAX(1, maxKf));
            for (NSUInteger i = 0; i < maxKf; i++) {
                NSString *kp = kfs[i];
                ARDynamicBox *kfWrap =
                    [[ARDynamicBox alloc] initWithFrame:NSMakeRect(kx, innerY, kfW, mediaH)];
                kfWrap.cornerRadius = 6;
                kfWrap.bgColor = arStageBg();
                kfWrap.borderColor = arCardBorder();
                kfWrap.borderWidth = 0.8;
                kfWrap.wantsLayer = YES;
                kfWrap.layer.masksToBounds = YES;
                NSButton *kbBtn =
                    [[NSButton alloc] initWithFrame:NSMakeRect(0, 0, kfW, mediaH)];
                kbBtn.bordered = NO;
                kbBtn.title = @"";
                kbBtn.imageScaling = NSImageScaleProportionallyDown;
                kbBtn.target = self;
                kbBtn.action = @selector(openHistoryFile:);
                kbBtn.identifier = kp;
                kbBtn.toolTip = L(@"点击查看关键帧", @"Click to open keyframe");
                [kfWrap addSubview:kbBtn];
                [card addSubview:kfWrap];
                __weak NSButton *weakKbBtn = kbBtn;
                arLoadThumbAsync(kp, 360, ^(NSImage *kImg) {
                  weakKbBtn.image = kImg;
                });
                kx += kfW + 8;
            }
            innerY += mediaH + 10;
        }

        NSTextField *noteLbl = [NSTextField wrappingLabelWithString:displayNote];
        noteLbl.frame = NSMakeRect(14, innerY, textW, noteH);
        noteLbl.font = [NSFont systemFontOfSize:13];
        noteLbl.textColor =
            noteText.length ? NSColor.labelColor : NSColor.secondaryLabelColor;
        noteLbl.selectable = YES;
        [card addSubview:noteLbl];
        innerY += noteH + 6;

        if (ocr.length) {
            NSString *ocrLine = [NSString
                stringWithFormat:@"OCR: %@",
                                 [ocr stringByReplacingOccurrencesOfString:@"\n" withString:@" "]];
            caption(card, ocrLine, NSMakeRect(14, innerY, textW, 16), 11, NO);
        }

        [doc addSubview:card];
        y += cy + 12;
        num++;
    }

    if (!entries.count) {
        caption(doc, L(@"该记录暂无明细内容。", @"No detailed items found."),
                NSMakeRect(12, 24, cardW - 24, 22), 13, NO);
    }
    doc.frame = NSMakeRect(0, 0, W - pad * 2, MAX(listH, y + 12));
}
- (void)drawHistory {
    if (!self.detail || !self.showingHistory)
        return;
    if (self.selectedHistoryIndex >= 0 &&
        self.selectedHistoryIndex < (NSInteger)self.historyItems.count) {
        [self drawHistoryDetail:self.historyItems[self.selectedHistoryIndex]
                          index:self.selectedHistoryIndex];
        return;
    }
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width, H = v.bounds.size.height, pad = 28;
    NSString *savedQ = self.historySearch.stringValue ?: @"";
    v.subviews = @[];
    iconBadge(v, @"clock.arrow.circlepath", arAccentBlue(), NSMakeRect(pad, 30, 32, 32));
    NSTextField *hTitle =
        caption(v, L(@"最近发送", @"History"), NSMakeRect(pad + 42, 26, 260, 26), 20, YES);
    hTitle.font = [NSFont systemFontOfSize:20 weight:NSFontWeightBold];
    caption(v,
            L(@"点击任意记录查看全部截图、录屏与批注详情，或一键重发 / 复制 Markdown",
              @"Click any batch to view screenshots & notes, resend to another agent, or copy Markdown"),
            NSMakeRect(pad + 42, 52, W - pad * 2 - 140, 17), 12, NO);
    actionBtn(v, L(@"刷新", @"Refresh"), NSMakeRect(W - pad - 82, 31, 82, 28), self,
              @selector(showHistory:), ARBtnSecondary, @"arrow.clockwise");

    ARSearchBar *hsb =
        [[ARSearchBar alloc] initWithFrame:NSMakeRect(pad, 84, W - pad * 2, 34)];
    hsb.field.placeholderString =
        L(@"搜索历史批注内容、应用或 Agent", @"Search history notes, apps, or agents");
    hsb.field.stringValue = savedQ;
    hsb.field.delegate = self;
    [hsb syncAccessories];
    [v addSubview:hsb];
    self.historySearchBar = hsb;
    self.historySearch = hsb.field;

    CGFloat listTop = 130;
    CGFloat listH = MAX(140, H - listTop - 16);
    self.historyScroll = scroller(v, NSMakeRect(pad, listTop, W - pad * 2, listH));
    [self drawHistoryListRows];
}
- (void)drawHistoryListRows {
    if (!self.historyScroll)
        return;
    NSView *doc = self.historyScroll.documentView;
    CGFloat rowW = self.historyScroll.bounds.size.width;
    CGFloat listH = self.historyScroll.bounds.size.height;
    doc.subviews = @[];
    NSString *q = self.historySearch.stringValue ?: @"";
    NSInteger n = 0;
    for (NSInteger rawIdx = 0; rawIdx < (NSInteger)self.historyItems.count; rawIdx++) {
        NSDictionary *item = self.historyItems[rawIdx];
        if (q.length) {
            NSString *hay = [NSString stringWithFormat:@"%@ %@ %@ %@",
                                                       item[@"preview"] ?: @"",
                                                       item[@"name"] ?: @"",
                                                       item[@"agent"] ?: @"",
                                                       item[@"markdown"] ?: @""];
            if (![hay localizedCaseInsensitiveContainsString:q])
                continue;
        }
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 82, rowW, 74), self,
                             @selector(openHistoryDetail:), rawIdx, NO, item[@"name"]);
        r.cardStyle = YES;
        NSString *thumbPath = item[@"thumb_path"] ?: @"";
        BOOL hasThumb = thumbPath.length &&
                        [NSFileManager.defaultManager isReadableFileAtPath:thumbPath];
        CGFloat textX = 14;
        if (hasThumb) {
            NSImageView *iv = [[NSImageView alloc] initWithFrame:NSMakeRect(12, 11, 78, 52)];
            iv.imageScaling = NSImageScaleProportionallyUpOrDown;
            iv.wantsLayer = YES;
            iv.layer.cornerRadius = 7;
            iv.layer.backgroundColor = arStageBg().CGColor;
            iv.layer.masksToBounds = YES;
            iv.layer.borderWidth = 0.8;
            iv.layer.borderColor = arCardBorder().CGColor;
            [r addSubview:iv];
            __weak NSImageView *weakIv = iv;
            arLoadThumbAsync(thumbPath, 180, ^(NSImage *img) {
              weakIv.image = img;
            });
            textX = 102;
        }

        NSString *title = item[@"preview"];
        if (!title.length)
            title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
        caption(r, title, NSMakeRect(textX, 13, rowW - textX - 196, 20), 13.5, YES);

        NSString *statusLabel = L(@"已记录", @"Saved");
        NSColor *statusColor = NSColor.secondaryLabelColor;
        if ([item[@"completed"] boolValue]) {
            statusLabel = L(@"已完成", @"Done");
            statusColor = NSColor.systemGreenColor;
        } else if ([item[@"delivery"] isEqual:@"sent"] || [item[@"delivery"] isEqual:@"launched"]) {
            statusLabel = L(@"已送达", @"Sent");
            statusColor = arAccentBlue();
        } else if ([item[@"delivery"] isEqual:@"local"]) {
            statusLabel = L(@"已复制", @"Copied");
            statusColor = NSColor.secondaryLabelColor;
        } else if ([item[@"delivery"] isEqual:@"blocked"] || [item[@"delivery"] isEqual:@"uncertain"]) {
            statusLabel = L(@"待确认", @"Pending");
            statusColor = NSColor.systemOrangeColor;
        }
        pillBadge(r, statusLabel, NSMakeRect(rowW - 196, 27, 58, 20), statusColor,
                  [statusColor colorWithAlphaComponent:0.13]);
        ARActionButton *cpBtn =
            actionBtn(r, L(@"复制 MD", @"Copy MD"), NSMakeRect(rowW - 130, 24, 96, 26), self,
                      @selector(copyHistoryRow:), ARBtnSecondary, @"doc.on.doc");
        cpBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        cpBtn.tag = rawIdx;
        cpBtn.identifier = @"copyBtn";
        NSImageView *chev = [NSImageView
            imageViewWithImage:[NSImage imageWithSystemSymbolName:@"chevron.right"
                                         accessibilityDescription:nil]];
        chev.frame = NSMakeRect(rowW - 24, 30, 12, 14);
        chev.contentTintColor = NSColor.secondaryLabelColor;
        [r addSubview:chev];

        NSMutableArray *meta = [NSMutableArray array];
        if ([item[@"agent"] length])
            [meta addObject:item[@"agent"]];
        NSInteger shots = [item[@"shot_count"] integerValue];
        NSInteger recs = [item[@"rec_count"] integerValue];
        if (shots > 0)
            [meta addObject:[NSString stringWithFormat:L(@"%ld 图", @"%ld shot"), (long)shots]];
        if (recs > 0)
            [meta addObject:[NSString stringWithFormat:L(@"%ld 录屏", @"%ld video"), (long)recs]];
        NSString *tStr = relativeTimeText([item[@"created"] doubleValue]);
        if (tStr.length)
            [meta addObject:tStr];
        if ([item[@"delivery_error"] length])
            r.toolTip = item[@"delivery_error"];
        caption(r, [meta componentsJoinedByString:@" · "],
                NSMakeRect(textX, 41, rowW - textX - 196, 17), 11.5, NO);
        n++;
    }
    doc.frame = NSMakeRect(0, 0, rowW, MAX(listH, n * 82));
    if (!n) {
        ARCardView *empty = cardBox(doc, NSMakeRect(0, 12, rowW, 136));
        iconBadge(empty, q.length ? @"magnifyingglass" : @"viewfinder.circle.fill", arAccentBlue(),
                  NSMakeRect(floor((rowW - 36) * 0.5), 24, 36, 36));
        NSTextField *et = caption(
            empty,
            q.length ? L(@"没有匹配的历史记录", @"No matching history items")
                     : L(@"还没有发送过批注", @"No annotations sent yet"),
            NSMakeRect(20, 70, rowW - 40, 20), 14, YES);
        et.alignment = NSTextAlignmentCenter;
        NSTextField *es = caption(
            empty,
            q.length ? L(@"试试其他关键词，或按 Esc 清空搜索。",
                         @"Try another keyword, or press Esc to clear search.")
                     : L(@"在任意窗口按下 ⌥⇧A 点选或框选，即可将视觉修改意见发给 AI。",
                         @"Press ⌥⇧A in any window to capture, mark up, and send visual feedback."),
            NSMakeRect(20, 96, rowW - 40, 18), 12.5, NO);
        es.alignment = NSTextAlignmentCenter;
    }
}
- (void)deleteHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *rid = item[@"id"] ?: @"";
    if (!rid.length)
        return;
    NSAlert *confirm = [NSAlert new];
    confirm.messageText = L(@"删除这条历史记录？", @"Delete this history record?");
    confirm.informativeText =
        L(@"将同时清理对应的本地截图和录屏缓存，且无法恢复。",
          @"This permanently removes its saved screenshots and recordings.");
    confirm.alertStyle = NSAlertStyleWarning;
    [confirm addButtonWithTitle:L(@"删除", @"Delete")];
    [confirm addButtonWithTitle:L(@"取消", @"Cancel")];
    if ([confirm runModal] != NSAlertFirstButtonReturn)
        return;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"delete_history", @"id" : rid}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if ([reply isKindOfClass:NSDictionary.class] && !reply[@"error"]) {
            self.storageStats = reply;
            NSMutableArray *updated = [self.historyItems mutableCopy];
            if (sender.tag < (NSInteger)updated.count)
                [updated removeObjectAtIndex:sender.tag];
            self.historyItems = updated;
            self.selectedHistoryIndex = -1;
            if ([(self.pendingVerifyInfo[@"id"] ?: @"") isEqualToString:rid]) {
                self.pendingVerifyInfo = nil;
                [self layoutFloatingDock];
                [self syncFloatingDock];
            }
            arHaptic(NSHapticFeedbackPatternGeneric);
            [self drawHistory];
        } else {
            alert(L(@"删除失败", @"Delete Failed"), reply[@"error"] ?: @"");
        }
      });
    });
}
- (void)resendHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *rid = item[@"id"] ?: @"";
    if (!rid.length || !self.target.length)
        return;
    sender.enabled = NO;
    NSString *prevTitle = sender.title;
    sender.title = L(@"发送中…", @"Sending…");
    [sender setNeedsDisplay:YES];
    NSString *target = self.target;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply =
          [self bridge:@{@"client" : @"resend_history", @"id" : rid, @"target" : target}];
      dispatch_async(dispatch_get_main_queue(), ^{
        sender.enabled = YES;
        if ([reply[@"ok"] boolValue]) {
            arHaptic(NSHapticFeedbackPatternGeneric);
            NSMutableArray *updated = [self.historyItems mutableCopy];
            if (sender.tag >= 0 && sender.tag < (NSInteger)updated.count) {
                NSMutableDictionary *patched = [updated[sender.tag] mutableCopy];
                patched[@"delivery"] = reply[@"delivery"] ?: @"sent";
                if ([reply[@"agent"] length])
                    patched[@"agent"] = reply[@"agent"];
                patched[@"delivery_error"] = @"";
                updated[sender.tag] = patched;
                self.historyItems = updated;
            }
            sender.title = L(@"已重发 ✓", @"Sent ✓");
            [self flashDockToast:L(@"✓ 已重发", @"✓ Resent")];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1.8 * NSEC_PER_SEC),
                           dispatch_get_main_queue(), ^{
                             sender.title = prevTitle;
                             [sender setNeedsDisplay:YES];
                           });
        } else {
            sender.title = prevTitle;
            alert(L(@"重发未送达", @"Resend Failed"),
                  reply[@"delivery_error"] ?: reply[@"error"]
                      ?: L(@"请检查目标 Agent 是否在线。", @"Check if target agent is reachable."));
        }
        [sender setNeedsDisplay:YES];
      });
    });
}
- (void)copyHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *md = item[@"markdown"] ?: item[@"message"] ?: @"";
    if (!md.length)
        return;
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:md forType:NSPasteboardTypeString];
    NSButton *targetBtn = sender;
    if ([sender isKindOfClass:ARRow.class]) {
        for (NSView *sv in sender.subviews) {
            if ([sv isKindOfClass:NSButton.class] && [sv.identifier isEqual:@"copyBtn"]) {
                targetBtn = (NSButton *)sv;
                break;
            }
        }
    }
    NSString *copiedLbl = L(@"已复制 ✓", @"Copied ✓");
    if ([targetBtn.title isEqual:copiedLbl])
        return;
    NSString *prevTitle = targetBtn.title;
    targetBtn.title = copiedLbl;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1.5 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      if ([targetBtn.title isEqual:copiedLbl])
          targetBtn.title = prevTitle ?: L(@"复制 MD", @"Copy MD");
    });
}
- (void)general:(id)sender {
    if (self.binding)
        return;
    if (self.agentRows.count)
        self.loadID++;
    [self stopLiveSessionsTimer];
    self.showingSettings = YES;
    self.showingHistory = NO;
    [self drawSidebar];
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width, H = v.bounds.size.height, pad = 28;
    v.subviews = @[];
    iconBadge(v, @"gearshape.fill", arAccentBlue(), NSMakeRect(pad, 30, 32, 32));
    NSTextField *gTitle =
        caption(v, L(@"通用设置", @"General Settings"), NSMakeRect(pad + 42, 26, 360, 26), 20, YES);
    gTitle.font = [NSFont systemFontOfSize:20 weight:NSFontWeightBold];
    caption(v,
            L(@"悬浮条、系统权限、快捷键、存储清理与版本更新",
              @"Dock behavior, permissions, shortcuts, storage, and updates"),
            NSMakeRect(pad + 42, 52, W - pad * 2 - 44, 17), 12, NO);

    CGFloat footY = H - 64;
    NSScrollView *scroll = scroller(v, NSMakeRect(0, 78, W, MAX(120, footY - 82)));
    NSView *body = scroll.documentView;
    CGFloat bw = W - pad * 2;
    CGFloat y = 6;
    CGFloat ip = 16; // inner card horizontal padding

    // Card 1: Floating Dock
    caption(body, L(@"悬浮条", @"FLOATING DOCK"), NSMakeRect(pad + 4, y, 260, 16), 11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    NSUInteger hiddenCnt = arHiddenDockApps().count;
    CGFloat dockH = hiddenCnt > 0 ? 142 : 98;
    ARCardView *dockCard = cardBox(body, NSMakeRect(pad, y, bw, dockH));
    NSSwitch *toggle = [[NSSwitch alloc] initWithFrame:NSMakeRect(bw - ip - 42, 13, 42, 24)];
    toggle.state =
        self.dockEnabled && !self.dockDismissed ? NSControlStateValueOn : NSControlStateValueOff;
    toggle.target = self;
    toggle.action = @selector(toggleDockEnabled:);
    [dockCard addSubview:toggle];
    caption(dockCard, L(@"自动显示在当前应用上方", @"Auto-show floating dock on active windows"),
            NSMakeRect(ip, 15, bw - ip * 2 - 54, 19), 13, NO)
        .textColor = NSColor.labelColor;
    hairline(dockCard, ip, 49, bw - ip * 2);
    caption(dockCard,
            L(@"拖动左侧六个点调整位置 · 右键可按应用屏蔽",
              @"Drag the six dots to move · right-click dock to hide per app"),
            NSMakeRect(ip, 64, bw - ip * 2 - 134, 18), 12.5, NO);
    actionBtn(dockCard, L(@"恢复默认位置", @"Reset Position"),
              NSMakeRect(bw - ip - 118, 59, 118, 28), self, @selector(resetPlacement:),
              ARBtnSecondary, @"arrow.counterclockwise");
    if (hiddenCnt > 0) {
        hairline(dockCard, ip, 97, bw - ip * 2);
        caption(dockCard,
                [NSString stringWithFormat:L(@"已屏蔽 %lu 个应用的悬浮条",
                                             @"Dock hidden in %lu app(s)"),
                                           (unsigned long)hiddenCnt],
                NSMakeRect(ip, 111, bw - ip * 2 - 140, 18), 12.5, NO);
        actionBtn(dockCard, L(@"清除屏蔽", @"Clear Hidden"),
                  NSMakeRect(bw - ip - 118, 106, 118, 28), self, @selector(clearHiddenDockApps:),
                  ARBtnSubtle, @"eye");
    }
    y += dockH + 18;

    // Card 2: Permissions & Signing
    caption(body, L(@"系统权限与签名", @"PERMISSIONS & SIGNING"), NSMakeRect(pad + 4, y, 280, 16),
            11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    ARCardView *permCard = cardBox(body, NSMakeRect(pad, y, bw, 148));
    for (int i = 0; i < 2; i++) {
        CGFloat ry = i * 49;
        BOOL ok = i ? AXIsProcessTrusted() : CGPreflightScreenCaptureAccess();
        caption(permCard,
                i ? L(@"辅助功能 · 识别元素、层级与窗口", @"Accessibility · Element & URL inspection")
                  : L(@"屏幕录制 · 截图、OCR 与选区录屏", @"Screen Recording · Capture, OCR & video"),
                NSMakeRect(ip, ry + 15, bw - ip * 2 - 200, 19), 13, NO)
            .textColor = NSColor.labelColor;
        if (ok) {
            pillBadge(permCard, L(@"已授权", @"Granted"), NSMakeRect(bw - ip - 68, ry + 15, 68, 20),
                      NSColor.systemGreenColor,
                      [NSColor.systemGreenColor colorWithAlphaComponent:0.14]);
        } else {
            pillBadge(permCard, L(@"未授权", @"Missing"),
                      NSMakeRect(bw - ip - 210, ry + 15, 66, 20), NSColor.systemOrangeColor,
                      [NSColor.systemOrangeColor colorWithAlphaComponent:0.14]);
            actionBtn(permCard, L(@"打开系统设置", @"Open Settings"),
                      NSMakeRect(bw - ip - 136, ry + 11, 136, 28), self,
                      i ? @selector(access:) : @selector(openScreenSettings:), ARBtnSecondary,
                      @"arrow.up.forward.square");
        }
        hairline(permCard, ip, ry + 49, bw - ip * 2);
    }
    caption(permCard,
            L(@"本地代码签名 · 更新重编后保留权限",
              @"Code Signing · Keeps TCC permissions across rebuilds"),
            NSMakeRect(ip, 113, bw - ip * 2 - 220, 19), 13, NO)
        .textColor = NSColor.labelColor;
    if (self.signingStable) {
        pillBadge(permCard, L(@"持久化签名", @"Persistent"), NSMakeRect(bw - ip - 82, 113, 82, 20),
                  NSColor.systemGreenColor,
                  [NSColor.systemGreenColor colorWithAlphaComponent:0.14]);
    } else {
        pillBadge(permCard, L(@"临时签名", @"Ad-hoc"), NSMakeRect(bw - ip - 210, 113, 66, 20),
                  NSColor.systemOrangeColor,
                  [NSColor.systemOrangeColor colorWithAlphaComponent:0.14]);
        ARActionButton *sigBtn =
            actionBtn(permCard,
                      self.settingUpSigning ? L(@"配置中…", @"Setting up…")
                                            : L(@"开启持久化签名", @"Enable Signing"),
                      NSMakeRect(bw - ip - 136, 109, 136, 28), self, @selector(setupSigningNow:),
                      ARBtnPrimary, @"checkmark.seal.fill");
        sigBtn.enabled = !self.settingUpSigning;
    }
    y += 148 + 18;

    // Card 3: Global Shortcuts
    caption(body, L(@"快捷键（点击按钮可自定义）", @"GLOBAL SHORTCUTS (CLICK TO RECORD)"),
            NSMakeRect(pad + 4, y, 360, 16), 11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    ARCardView *hkCard = cardBox(body, NSMakeRect(pad, y, bw, 89));
    uint32_t codeA = kVK_ANSI_A, modsA = optionKey | shiftKey;
    uint32_t codeR = kVK_ANSI_R, modsR = optionKey | shiftKey;
    arLoadHotkey(ARHotkeyAnnotateKey, kVK_ANSI_A, optionKey | shiftKey, &codeA, &modsA);
    arLoadHotkey(ARHotkeyRecordKey, kVK_ANSI_R, optionKey | shiftKey, &codeR, &modsR);

    __weak Desk *weakSelf = self;
    caption(hkCard, L(@"点选 / 框选", @"Annotate"), NSMakeRect(ip, 15, 86, 19), 13, NO).textColor =
        NSColor.labelColor;
    ARHotkeyRecorderButton *recA =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(ip + 84, 11, 90, 28)];
    recA.currentKeyCode = codeA;
    recA.currentMods = modsA;
    [recA refreshTitle];
    recA.onRecord = ^(uint32_t kc, uint32_t m) {
      arSaveHotkey(ARHotkeyAnnotateKey, kc, m);
      if (![weakSelf registerGlobalHotkeys]) {
          alert(L(@"快捷键冲突", @"Shortcut Conflict"),
                L(@"该快捷键可能已被其他应用占用，请换一个组合。",
                  @"That shortcut may be in use by another app. Try another combo."));
      }
      [weakSelf refreshPermissionMenu];
    };
    [hkCard addSubview:recA];

    caption(hkCard, L(@"选区录屏", @"Record"), NSMakeRect(ip + 194, 15, 68, 19), 13, NO).textColor =
        NSColor.labelColor;
    ARHotkeyRecorderButton *recR =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(ip + 260, 11, 90, 28)];
    recR.currentKeyCode = codeR;
    recR.currentMods = modsR;
    [recR refreshTitle];
    recR.onRecord = ^(uint32_t kc, uint32_t m) {
      arSaveHotkey(ARHotkeyRecordKey, kc, m);
      [weakSelf registerGlobalHotkeys];
      [weakSelf refreshPermissionMenu];
    };
    [hkCard addSubview:recR];
    actionBtn(hkCard, L(@"恢复默认", @"Reset"), NSMakeRect(bw - ip - 102, 11, 102, 28), self,
              @selector(resetHotkeys:), ARBtnSecondary, @"arrow.counterclockwise");
    hairline(hkCard, ip, 49, bw - ip * 2);
    caption(hkCard,
            L(@"框选时按 Tab / ↑ 或滚轮扩大到父容器 · Space 选整窗 · C 复制取色 · Esc 取消",
              @"Capture: Tab / ↑ / scroll expands parent · Space snaps window · C copies #HEX · Esc cancels"),
            NSMakeRect(ip, 60, bw - ip * 2, 18), 11.5, NO);
    y += 89 + 18;

    // Card 4: Language & Startup
    caption(body, L(@"语言与启动", @"LANGUAGE & STARTUP"), NSMakeRect(pad + 4, y, 260, 16), 11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    BOOL hasLoginRow = NO;
    if (@available(macOS 13.0, *))
        hasLoginRow = YES;
    CGFloat langH = hasLoginRow ? 98 : 50;
    ARCardView *langCard = cardBox(body, NSMakeRect(pad, y, bw, langH));
    caption(langCard, L(@"界面语言 / Language", @"Interface Language"),
            NSMakeRect(ip, 15, 220, 19), 13, NO)
        .textColor = NSColor.labelColor;
    NSSegmentedControl *langSeg = [NSSegmentedControl
        segmentedControlWithLabels:@[ L(@"跟随系统", @"Auto"), @"中文", @"English" ]
                      trackingMode:NSSegmentSwitchTrackingSelectOne
                            target:self
                            action:@selector(languageChanged:)];
    langSeg.controlSize = NSControlSizeSmall;
    NSString *langPref = [NSUserDefaults.standardUserDefaults stringForKey:ARLanguageKey] ?: @"auto";
    langSeg.selectedSegment =
        [langPref isEqualToString:@"zh"] ? 1 : ([langPref isEqualToString:@"en"] ? 2 : 0);
    langSeg.frame = NSMakeRect(bw - ip - 188, 14, 188, 22);
    [langCard addSubview:langSeg];
    if (@available(macOS 13.0, *)) {
        hairline(langCard, ip, 49, bw - ip * 2);
        BOOL isAppBundle = [NSBundle.mainBundle.bundlePath hasSuffix:@".app"];
        caption(langCard, L(@"登录 macOS 时自动启动 AgentReview", @"Launch AgentReview at login"),
                NSMakeRect(ip, 64, 340, 19), 13, NO)
            .textColor = NSColor.labelColor;
        NSSwitch *loginSw = [[NSSwitch alloc] initWithFrame:NSMakeRect(bw - ip - 42, 62, 42, 24)];
        loginSw.enabled = isAppBundle;
        loginSw.toolTip = isAppBundle ? L(@"开机自动启动菜单栏客户端", @"Launch menu bar app at login")
                                      : L(@"仅从 .app 包运行时可用", @"Requires .app bundle");
        loginSw.state = (isAppBundle && SMAppService.mainAppService.status == SMAppServiceStatusEnabled)
                            ? NSControlStateValueOn
                            : NSControlStateValueOff;
        loginSw.target = self;
        loginSw.action = @selector(toggleLaunchAtLogin:);
        [langCard addSubview:loginSw];
    }
    y += langH + 18;

    // Card 4.5: Smart Vision Token Saver (28px patch-aligned scaling + keyframe dedup + locator)
    caption(body, L(@"智能省 TOKEN 引擎", @"SMART TOKEN SAVER"), NSMakeRect(pad + 4, y, 280, 16),
            11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    ARCardView *tokCard = cardBox(body, NSMakeRect(pad, y, bw, 98));
    caption(tokCard, L(@"AI 视觉压缩模式", @"Vision token mode"),
            NSMakeRect(ip, 15, bw - ip * 2 - 266, 19), 13, NO)
        .textColor = NSColor.labelColor;
    NSArray<NSString *> *vmLabels =
        arUseEnglish() ? @[ @"Eco (756px)", @"Balanced (1008px)", @"Original" ]
                       : @[ @"极致省流", @"标准省流 (推荐)", @"原图无损" ];
    NSSegmentedControl *vmSeg = [NSSegmentedControl
        segmentedControlWithLabels:vmLabels
                      trackingMode:NSSegmentSwitchTrackingSelectOne
                            target:self
                            action:@selector(visionModeChanged:)];
    vmSeg.controlSize = NSControlSizeSmall;
    NSString *vMode = self.tokenSavings[@"vision_mode"] ?: @"balanced";
    vmSeg.selectedSegment =
        [vMode isEqual:@"eco"] ? 0 : ([vMode isEqual:@"original"] ? 2 : 1);
    vmSeg.frame = NSMakeRect(bw - ip - 256, 14, 256, 22);
    [tokCard addSubview:vmSeg];
    hairline(tokCard, ip, 49, bw - ip * 2);
    NSString *savedFmt = self.tokenSavings[@"tokens_saved_formatted"] ?: @"0";
    caption(tokCard,
            L(@"智能缩图省 60% 视觉 Token · 录屏去重 · 源码反查",
              @"~60% fewer vision tokens · dedup frames · instant locate"),
            NSMakeRect(ip, 64, bw - ip * 2 - 172, 18), 11.5, NO);
    NSString *savedBadgeTxt =
        [NSString stringWithFormat:L(@"⚡ 已省 %@ Tokens", @"⚡ Saved %@ tok"), savedFmt];
    pillBadge(tokCard, savedBadgeTxt, NSMakeRect(bw - ip - 160, 62, 160, 22),
              NSColor.systemGreenColor, [NSColor.systemGreenColor colorWithAlphaComponent:0.13]);
    y += 98 + 18;

    // Card 5: Storage & Auto-Cleanup
    caption(body, L(@"存储与自动清理", @"STORAGE & AUTO-CLEANUP"), NSMakeRect(pad + 4, y, 260, 16),
            11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    ARCardView *stoCard = cardBox(body, NSMakeRect(pad, y, bw, 98));
    NSString *usedStr = self.storageStats[@"formatted_size"] ?: @"--";
    NSInteger recCnt = [self.storageStats[@"review_count"] integerValue];
    NSInteger retDays =
        self.storageStats[@"retention_days"] ? [self.storageStats[@"retention_days"] integerValue]
                                             : 30;
    NSString *storageLine = [NSString
        stringWithFormat:L(@"本地缓存：%@ · %ld 条历史记录", @"Local storage: %@ · %ld record(s)"),
                         usedStr, (long)recCnt];
    caption(stoCard, storageLine, NSMakeRect(ip, 15, bw - ip * 2 - 208, 19), 13, NO).textColor =
        NSColor.labelColor;
    ARActionButton *clearAllBtn =
        actionBtn(stoCard, L(@"清空全部", @"Clear All"), NSMakeRect(bw - ip - 86, 11, 86, 26), self,
                  @selector(clearAllHistoryNow:), ARBtnDanger, @"trash");
    clearAllBtn.enabled = !self.pruningStorage && recCnt > 0;
    ARActionButton *pruneBtn =
        actionBtn(stoCard,
                  self.pruningStorage ? L(@"清理中…", @"Cleaning…")
                                      : L(@"立即清理", @"Clean Expired"),
                  NSMakeRect(bw - ip - 190, 11, 98, 26), self, @selector(pruneExpiredNow:),
                  ARBtnSecondary, @"sparkles");
    pruneBtn.enabled = !self.pruningStorage;
    hairline(stoCard, ip, 49, bw - ip * 2);
    caption(stoCard, L(@"自动清理过时记录", @"Auto-delete expired after"),
            NSMakeRect(ip, 64, 190, 19), 13, NO)
        .textColor = NSColor.labelColor;
    NSArray<NSString *> *retLabels = arUseEnglish()
                                         ? @[ @"7d", @"14d", @"30d", @"90d", @"Never" ]
                                         : @[ @"7 天", @"14 天", @"30 天", @"90 天", @"从不" ];
    NSSegmentedControl *retSeg = [NSSegmentedControl
        segmentedControlWithLabels:retLabels
                      trackingMode:NSSegmentSwitchTrackingSelectOne
                            target:self
                            action:@selector(retentionChanged:)];
    retSeg.controlSize = NSControlSizeSmall;
    retSeg.enabled = !self.pruningStorage;
    NSInteger retIdx = 2;
    if (retDays == 7)
        retIdx = 0;
    else if (retDays == 14)
        retIdx = 1;
    else if (retDays == 30)
        retIdx = 2;
    else if (retDays == 90)
        retIdx = 3;
    else if (retDays == 0)
        retIdx = 4;
    retSeg.selectedSegment = retIdx;
    retSeg.frame = NSMakeRect(bw - ip - 244, 63, 244, 22);
    [stoCard addSubview:retSeg];
    y += 98 + 18;

    // Card 5.5: 1-Click MCP Integrations (covers Cursor, Windsurf, OpenCode + CLI agents)
    caption(body, L(@"MCP 一键接入（支持 Cursor / Windsurf / OpenCode 等）",
                    @"ONE-CLICK MCP INTEGRATIONS"),
            NSMakeRect(pad + 4, y, 420, 16), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    ARCardView *mcpCard = cardBox(body, NSMakeRect(pad, y, bw, 94));
    NSArray<NSArray<NSString *> *> *mcpHosts = @[
        @[ @"claude", @"Claude Code" ],
        @[ @"codex", @"Codex" ],
        @[ @"cursor", @"Cursor" ],
        @[ @"gemini", @"Gemini CLI" ],
        @[ @"windsurf", @"Windsurf" ],
        @[ @"opencode", @"OpenCode" ],
    ];
    CGFloat colGap = 10.0;
    CGFloat colW = floor((bw - ip * 2 - colGap * 2) / 3.0);
    for (NSUInteger i = 0; i < mcpHosts.count; i++) {
        NSString *hk = mcpHosts[i][0];
        NSString *hl = mcpHosts[i][1];
        BOOL on = [self.integrations[hk] boolValue];
        CGFloat cx = ip + (i % 3) * (colW + colGap);
        CGFloat cy = (i < 3) ? 14.0 : 52.0;
        NSString *lbl = on ? [NSString stringWithFormat:@"%@ · %@", hl, L(@"已接入", @"On")] : hl;
        ARActionButton *mb = actionBtn(mcpCard, lbl, NSMakeRect(cx, cy, colW, 28), self,
                                       @selector(toggleSettingIntegration:),
                                       on ? ARBtnTint : ARBtnSecondary,
                                       on ? @"checkmark.circle.fill" : @"plus.circle");
        mb.identifier = hk;
        mb.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        mb.enabled = !self.integratingAgent;
        mb.toolTip = on ? L(@"点击断开 MCP 配置", @"Click to disconnect MCP")
                        : L(@"点击一键写入 MCP 配置", @"Click to install MCP config");
    }
    y += 94 + 18;

    // Card 6: Version & Updates
    caption(body, L(@"版本与更新", @"VERSION & UPDATES"), NSMakeRect(pad + 4, y, 260, 16), 11, YES)
        .textColor = NSColor.tertiaryLabelColor;
    y += 22;
    ARCardView *updCard = cardBox(body, NSMakeRect(pad, y, bw, 88));
    NSString *curVer =
        self.updateInfo[@"current"] ?: self.appVersion
            ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"]
            ?: @"0.6.1";
    BOOL hasUpd = [self.updateInfo[@"has_update"] boolValue];
    BOOL canAuto = [self.updateInfo[@"can_auto_update"] boolValue];
    NSString *latestVer = self.updateInfo[@"latest"] ?: @"";
    NSString *updErr = self.updateInfo[@"error"] ?: @"";
    NSString *verLine = [NSString stringWithFormat:L(@"当前版本 v%@", @"Version v%@"), curVer];
    caption(updCard, verLine, NSMakeRect(ip, 15, 134, 19), 13, YES).textColor = NSColor.labelColor;
    if (self.updatingApp) {
        pillBadge(updCard, L(@"正在更新…", @"Updating…"), NSMakeRect(ip + 136, 15, 78, 20),
                  arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.15]);
    } else if (self.checkingUpdate) {
        pillBadge(updCard, L(@"检查中…", @"Checking…"), NSMakeRect(ip + 136, 15, 74, 20),
                  NSColor.secondaryLabelColor, arSubtleSurface());
    } else if (hasUpd && latestVer.length) {
        NSString *badgeTxt = [NSString stringWithFormat:L(@"新版本 v%@", @"New v%@"), latestVer];
        pillBadge(updCard, badgeTxt, NSMakeRect(ip + 136, 15, 96, 20), arAccentBlue(),
                  [arAccentBlue() colorWithAlphaComponent:0.16]);
    } else if (updErr.length) {
        pillBadge(updCard, L(@"检查失败", @"Check Failed"), NSMakeRect(ip + 136, 15, 82, 20),
                  NSColor.systemOrangeColor,
                  [NSColor.systemOrangeColor colorWithAlphaComponent:0.14]);
    } else if (self.updateInfo) {
        pillBadge(updCard, L(@"已是最新", @"Up to Date"), NSMakeRect(ip + 136, 15, 74, 20),
                  NSColor.systemGreenColor,
                  [NSColor.systemGreenColor colorWithAlphaComponent:0.14]);
    }
    CGFloat rx = bw - ip;
    if (hasUpd) {
        ARActionButton *actBtn =
            actionBtn(updCard,
                      canAuto ? L(@"立即更新", @"Update Now") : L(@"发布页", @"Open Release"),
                      NSMakeRect(rx - 102, 11, 102, 26), self,
                      canAuto ? @selector(performUpdate:) : @selector(openReleasePage:),
                      ARBtnPrimary, @"arrow.down.circle.fill");
        actBtn.enabled = !self.updatingApp && !self.checkingUpdate;
        rx -= 108;
        if (canAuto) {
            ARActionButton *relBtn =
                actionBtn(updCard, L(@"日志", @"Notes"), NSMakeRect(rx - 62, 11, 62, 26), self,
                          @selector(openReleasePage:), ARBtnSubtle, nil);
            relBtn.enabled = !self.updatingApp;
            rx -= 68;
        }
    }
    ARActionButton *chkBtn =
        actionBtn(updCard, L(@"检查更新", @"Check Updates"), NSMakeRect(rx - 98, 11, 98, 26), self,
                  @selector(checkUpdateNow:), ARBtnSecondary, @"arrow.clockwise");
    chkBtn.enabled = !self.checkingUpdate && !self.updatingApp;
    hairline(updCard, ip, 49, bw - ip * 2);
    NSString *updHint =
        L(@"从 GitHub Releases 检测新版本，支持原地自动更新与重启。",
          @"Checks GitHub Releases with zero-rate-limit fallback and in-place upgrade.");
    if (self.updatingApp) {
        updHint = L(@"正在拉取最新代码、同步依赖并重编应用，请稍候…",
                    @"Fetching latest release, syncing dependencies, and rebuilding…");
    } else if (updErr.length) {
        updHint = updErr;
    } else if (hasUpd && [self.updateInfo[@"dirty"] boolValue]) {
        updHint = L(@"检测到本地仓库有未提交修改，为保护改动请手动 git pull 或打开发布页。",
                    @"Local git checkout has uncommitted changes; update manually or open Releases.");
    } else if (hasUpd && canAuto) {
        updHint = [NSString
            stringWithFormat:L(@"发现 v%@，点击「立即更新」将原地升级并自动重启。",
                               @"v%@ is ready. Click Update Now to upgrade and relaunch."),
                             latestVer];
    }
    caption(updCard, updHint, NSMakeRect(ip, 59, bw - ip * 2, 18), 11.5, NO);
    y += 88 + 20;
    body.frame = NSMakeRect(0, 0, W, MAX(scroll.bounds.size.height, y));

    ARDynamicBox *footBar = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(0, footY, W, 64)];
    footBar.flippedCoords = YES;
    footBar.bgColor = arCardBg();
    [v addSubview:footBar];
    hairline(footBar, 0, 0, W);
    NSString *envInfo = [NSString
        stringWithFormat:L(@"FFmpeg: %@ · 更改系统权限后可能需要重启",
                           @"FFmpeg: %@ · Relaunch after changing macOS permissions"),
                         self.hasFfmpeg ? L(@"已就绪", @"Ready")
                                        : L(@"未安装（录屏将保存为 .mov）", @"Not installed")];
    caption(footBar, envInfo, NSMakeRect(pad, 22, bw - 134, 20), 12.5, NO);
    actionBtn(footBar, L(@"重启应用", @"Relaunch"), NSMakeRect(W - pad - 116, 16, 116, 30), self,
              @selector(relaunch:), ARBtnSecondary, @"arrow.triangle.2.circlepath");
}
- (void)toggleLaunchAtLogin:(NSSwitch *)sw {
    if (@available(macOS 13.0, *)) {
        NSError *err = nil;
        if (sw.state == NSControlStateValueOn)
            [SMAppService.mainAppService registerAndReturnError:&err];
        else
            [SMAppService.mainAppService unregisterAndReturnError:&err];
        if (err) {
            sw.state = (SMAppService.mainAppService.status == SMAppServiceStatusEnabled)
                           ? NSControlStateValueOn
                           : NSControlStateValueOff;
            alert(@"无法修改开机自启", err.localizedDescription ?: @"请在系统设置 → 登录项中手动调整。");
        }
    }
}
- (void)openUpdateSettings:(id)sender {
    [self showClient:nil];
    [self general:nil];
}
- (void)checkUpdateSilent {
    [self runUpdateCheckForce:NO];
}
- (void)checkUpdateNow:(id)sender {
    [self runUpdateCheckForce:YES];
}
- (void)runUpdateCheckForce:(BOOL)force {
    if (self.checkingUpdate || self.updatingApp)
        return;
    self.checkingUpdate = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"check_update", @"force" : @(force)}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.checkingUpdate = NO;
        if ([reply isKindOfClass:NSDictionary.class]) {
            self.updateInfo = reply;
            BOOL hasUpd = [reply[@"has_update"] boolValue];
            NSString *latest = reply[@"latest"] ?: @"";
            if (hasUpd && latest.length) {
                self.updateMenuItem.title =
                    [NSString stringWithFormat:@"发现新版本 v%@…", latest];
                self.updateMenuItem.hidden = NO;
            } else {
                self.updateMenuItem.hidden = YES;
            }
        }
        [self drawSidebar];
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)performUpdate:(id)sender {
    if (self.updatingApp)
        return;
    NSString *tag = self.updateInfo[@"tag"] ?: @"";
    self.updatingApp = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSMutableDictionary *req = [@{@"client" : @"apply_update"} mutableCopy];
      if (tag.length)
          req[@"tag"] = tag;
      NSDictionary *reply = [self bridge:req];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.updatingApp = NO;
        if ([reply[@"ok"] boolValue]) {
            self.updateMenuItem.hidden = YES;
            self.updateInfo = @{
                @"current" : reply[@"updated_to"] ?: (self.appVersion ?: @"0.4.1"),
                @"latest" : reply[@"updated_to"] ?: (self.appVersion ?: @"0.4.1"),
                @"has_update" : @NO,
            };
            if ([reply[@"relaunch_required"] boolValue]) {
                [self relaunch:nil];
                return;
            }
            alert(@"更新完成", @"AgentReview 已是最新版本。");
        } else {
            alert(@"自动更新失败",
                  reply[@"error"] ?: @"无法完成自动更新，请点击「发布页」手动下载或终端更新。");
        }
        [self drawSidebar];
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)openReleasePage:(id)sender {
    NSString *urlStr = self.updateInfo[@"release_url"]
                           ?: @"https://github.com/vllbc/AgentReview/releases";
    NSURL *u = [NSURL URLWithString:urlStr];
    if (u)
        [NSWorkspace.sharedWorkspace openURL:u];
}
- (void)resetHotkeys:(id)sender {
    [NSUserDefaults.standardUserDefaults removeObjectForKey:ARHotkeyAnnotateKey];
    [NSUserDefaults.standardUserDefaults removeObjectForKey:ARHotkeyRecordKey];
    [self registerGlobalHotkeys];
    [self refreshPermissionMenu];
    if (self.showingSettings)
        [self general:nil];
}
- (void)languageChanged:(NSSegmentedControl *)seg {
    NSString *val = seg.selectedSegment == 1 ? @"zh" : (seg.selectedSegment == 2 ? @"en" : @"auto");
    [NSUserDefaults.standardUserDefaults setObject:val forKey:ARLanguageKey];
    [self registerGlobalHotkeys];
    [self refreshPermissionMenu];
    [self layoutFloatingDock];
    [self drawSidebar];
    if (self.showingSettings)
        [self general:nil];
}
- (void)setupSigningNow:(id)sender {
    if (self.settingUpSigning)
        return;
    self.settingUpSigning = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"setup_signing"}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.settingUpSigning = NO;
        if ([reply[@"ok"] boolValue]) {
            self.signingStable = YES;
            alert(L(@"持久化签名已开启", @"Persistent Signing Enabled"),
                  reply[@"next"] ?: L(@"后续更新将自动保留录屏与辅助功能权限。",
                                      @"Future rebuilds will preserve macOS permissions."));
        } else {
            alert(L(@"配置签名失败", @"Signing Setup Failed"),
                  reply[@"error"] ?: L(@"请重试或在终端运行 agentreview setup-signing。",
                                       @"Try again or run agentreview setup-signing in terminal."));
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)toggleSettingIntegration:(NSButton *)sender {
    NSString *key = sender.identifier;
    if (self.integratingAgent || !key.length)
        return;
    BOOL connected = [self.integrations[key] boolValue];
    self.integratingAgent = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self
          bridge:@{@"client" : connected ? @"disconnect_agent" : @"connect_agent", @"target" : key}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.integratingAgent = NO;
        if (reply[@"error"]) {
            alert(L(@"配置更新失败", @"Integration Failed"), reply[@"error"]);
        } else if ([reply[@"integrations"] isKindOfClass:NSDictionary.class]) {
            self.integrations = reply[@"integrations"];
            arHaptic(NSHapticFeedbackPatternGeneric);
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)toggleAgentIntegration:(id)sender {
    NSString *key = self.selectedAgent[@"id"];
    if (self.integratingAgent || !key.length)
        return;
    BOOL connected = [self.integrations[key] boolValue];
    self.integratingAgent = YES;
    [self layoutDetailForSessions];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self
          bridge:@{@"client" : connected ? @"disconnect_agent" : @"connect_agent", @"target" : key}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.integratingAgent = NO;
        if (reply[@"error"]) {
            alert(L(@"配置更新失败", @"Integration Failed"), reply[@"error"]);
        } else if ([reply[@"integrations"] isKindOfClass:NSDictionary.class]) {
            self.integrations = reply[@"integrations"];
            self.notice.stringValue =
                connected ? L(@"已移除该助手的 AgentReview MCP 配置",
                              @"Removed AgentReview MCP from this host")
                          : L(@"已写入 MCP 与 Skill 配置，重启助手即可生效",
                              @"MCP & Skill configured. Reload the agent to activate.");
            self.notice.textColor = NSColor.systemGreenColor;
        }
        [self layoutDetailForSessions];
      });
    });
}
- (void)visionModeChanged:(NSSegmentedControl *)seg {
    static NSString *const kModes[] = {@"eco", @"balanced", @"original"};
    NSInteger idx = seg.selectedSegment;
    if (idx < 0 || idx > 2)
        return;
    NSString *mode = kModes[idx];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"set_vision_mode", @"mode" : mode}];
      dispatch_async(dispatch_get_main_queue(), ^{
        if ([reply isKindOfClass:NSDictionary.class] && !reply[@"error"]) {
            self.tokenSavings = reply;
            arHaptic(NSHapticFeedbackPatternAlignment);
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)verifyHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *rid = item[@"id"] ?: @"";
    NSArray *rect = [item[@"screen_rect"] isKindOfClass:NSArray.class] ? item[@"screen_rect"] : nil;
    if (!rid.length || rect.count != 4)
        return;
    [self captureAndVerifyReviewId:rid screenRect:rect];
}
- (void)retentionChanged:(NSSegmentedControl *)seg {
    static const NSInteger kDays[] = {7, 14, 30, 90, 0};
    NSInteger idx = seg.selectedSegment;
    if (idx < 0 || idx > 4 || self.pruningStorage)
        return;
    NSInteger days = kDays[idx];
    self.pruningStorage = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"set_retention", @"days" : @(days)}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.pruningStorage = NO;
        if ([reply isKindOfClass:NSDictionary.class] && !reply[@"error"]) {
            self.storageStats = reply;
        } else if (reply[@"error"]) {
            alert(L(@"更新保留周期失败", @"Retention Update Failed"), reply[@"error"]);
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)pruneExpiredNow:(id)sender {
    if (self.pruningStorage)
        return;
    self.pruningStorage = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"prune_history", @"clear_all" : @NO}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.pruningStorage = NO;
        if ([reply isKindOfClass:NSDictionary.class] && !reply[@"error"]) {
            self.storageStats = reply;
            NSInteger del = [reply[@"deleted"] integerValue];
            NSString *freed = reply[@"freed_formatted"] ?: @"0 B";
            alert(L(@"清理完成", @"Cleanup Complete"),
                  del > 0 ? [NSString
                                stringWithFormat:L(@"已清理 %ld 条过时记录，释放 %@ 空间。",
                                                   @"Deleted %ld expired record(s), freed %@."),
                                                 (long)del, freed]
                          : L(@"当前没有超出保留期的过时记录。", @"No expired records to delete."));
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)clearAllHistoryNow:(id)sender {
    if (self.pruningStorage)
        return;
    NSAlert *confirm = [NSAlert new];
    confirm.messageText = L(@"清空全部历史记录？", @"Clear All History?");
    confirm.informativeText =
        L(@"这将永久删除所有历史批注、本地截图和录屏缓存，且无法恢复。",
          @"This permanently deletes all saved batches, screenshots, and recordings.");
    confirm.alertStyle = NSAlertStyleWarning;
    [confirm addButtonWithTitle:L(@"清空全部", @"Clear All")];
    [confirm addButtonWithTitle:L(@"取消", @"Cancel")];
    if ([confirm runModal] != NSAlertFirstButtonReturn)
        return;
    self.pruningStorage = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"prune_history", @"clear_all" : @YES}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.pruningStorage = NO;
        if ([reply isKindOfClass:NSDictionary.class] && !reply[@"error"]) {
            self.storageStats = reply;
            self.historyItems = @[];
            self.selectedHistoryIndex = -1;
            if (self.pendingVerifyInfo) {
                self.pendingVerifyInfo = nil;
                [self layoutFloatingDock];
                [self syncFloatingDock];
            }
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
