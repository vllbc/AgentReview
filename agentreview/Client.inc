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
          if (!s || s.binding)
              return NO;
          // Do not intercept while hotkey recorder or CJK IME composition is active
          if ([s.client.firstResponder isKindOfClass:ARHotkeyRecorderButton.class])
              return NO;
          if ([s.client.firstResponder isKindOfClass:NSTextView.class] &&
              [(NSTextView *)s.client.firstResponder hasMarkedText])
              return NO;
          NSEventModifierFlags mods = ev.modifierFlags & NSEventModifierFlagDeviceIndependentFlagsMask;
          NSString *kLower = ev.charactersIgnoringModifiers.lowercaseString;
          if (mods == NSEventModifierFlagCommand) {
              if ([kLower isEqual:@","]) {
                  [s general:nil];
                  return YES;
              }
              if ([kLower isEqual:@"r"]) {
                  if (s.showingHistory) [s showHistory:nil];
                  else if (!s.showingSettings) [s refreshCatalog:nil];
                  return YES;
              }
              if ([kLower isEqual:@"["] && s.showingHistory && s.selectedHistoryIndex >= 0) {
                  [s backToHistoryList:nil];
                  return YES;
              }
          }
          if (s.showingSettings)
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
              if (s.selectedHistoryIndex < 0 && s.historyScroll) {
                  NSMutableArray<ARRow *> *rows = [NSMutableArray array];
                  for (NSView *sub in s.historyScroll.documentView.subviews)
                      if ([sub isKindOfClass:ARRow.class]) [rows addObject:(ARRow *)sub];
                  if (rows.count && (ev.keyCode == kVK_DownArrow || ev.keyCode == kVK_UpArrow)) {
                      NSInteger cur = -1;
                      for (NSInteger ri = 0; ri < (NSInteger)rows.count; ri++)
                          if (rows[ri].selectedRow) { cur = ri; break; }
                      NSInteger next = (cur < 0)
                          ? (ev.keyCode == kVK_DownArrow ? 0 : (NSInteger)rows.count - 1)
                          : ((cur + (ev.keyCode == kVK_DownArrow ? 1 : -1) + (NSInteger)rows.count) % (NSInteger)rows.count);
                      for (NSInteger ri = 0; ri < (NSInteger)rows.count; ri++) {
                          rows[ri].selectedRow = (ri == next);
                          [rows[ri] setNeedsDisplay:YES];
                      }
                      s.historyFocusIndex = rows[next].tag;
                      [rows[next] scrollRectToVisible:NSInsetRect(rows[next].bounds, 0, -10)];
                      arHaptic(NSHapticFeedbackPatternAlignment);
                      return YES;
                  }
                  if (rows.count && (ev.keyCode == kVK_Return || ev.keyCode == kVK_ANSI_KeypadEnter)) {
                      ARRow *targetRow = nil;
                      for (ARRow *r in rows) if (r.selectedRow) { targetRow = r; break; }
                      if (!targetRow) targetRow = rows.firstObject;
                      if (targetRow) {
                          [s openHistoryDetail:targetRow];
                          return YES;
                      }
                  }
              }
              return NO;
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
          if (!s.filteredSessions.count)
              return NO;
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
              s.notice.stringValue = arDeliveryNoticeForSession(s.chosen);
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
// Mutations must always finish, even when a view refresh supersedes an older read.
- (void)performClientAction:(NSDictionary *)payload done:(void (^)(NSDictionary *))done {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSDictionary *reply=[self bridge:payload];
        dispatch_async(dispatch_get_main_queue(),^{
            done(reply ?: @{@"error":L(@"本地服务没有响应，请稍后重试。", @"No response from the local service. Try again.")});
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
            self.notice.stringValue = result[@"error"] ?: L(@"无法连接本地服务，请重试", @"Unable to reach local service. Try again.");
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
        @"force" : @(force),
        @"manual_only":@(getenv("AR_MANUAL_ONLY")!=NULL)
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
                     if ([data[@"extras"] isKindOfClass:NSDictionary.class])
                         self.extrasStatus = data[@"extras"];
                     if ([data[@"storage"] isKindOfClass:NSDictionary.class])
                         self.storageStats = data[@"storage"];
                     if ([data[@"token_savings"] isKindOfClass:NSDictionary.class])
                         self.tokenSavings = data[@"token_savings"];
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
    NSTextField *brand = caption(side, @"AgentReview", NSMakeRect(49, 43, 114, 20), 14, YES);
    brand.font = [NSFont systemFontOfSize:14 weight:NSFontWeightBold];
    NSString *verTag = [NSString stringWithFormat:@"v%@", self.appVersion ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"] ?: @"0.10.0"];
    NSTextField *verLbl = caption(side, verTag, NSMakeRect(sw - 64, 46, 48, 16), 10.5, NO);
    verLbl.font = [NSFont monospacedDigitSystemFontOfSize:10.5 weight:NSFontWeightRegular];
    verLbl.textColor = NSColor.tertiaryLabelColor;
    verLbl.alignment = NSTextAlignmentRight;

    NSTextField *small =
        caption(side, L(@"接收批注", @"RECEIVERS"), NSMakeRect(18, 80, 130, 15), 11, YES);
    small.textColor = NSColor.secondaryLabelColor;
    ARActionButton *refresh =
        actionBtn(side, @"", NSMakeRect(sw - 38, 76, 22, 22), self, @selector(refreshCatalog:),
                  ARBtnGhost, @"arrow.clockwise");
    refresh.cornerRadius = 6;
    refresh.symbolPointSize = 11.0;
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
        @"opencode" : @"terminal.fill",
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
        NSString *rowName = [key isEqual:@"manual"] ? L(@"手动复制", @"Manual Copy") : item[@"name"];
        ARRow *row = choiceRow(list.documentView, NSMakeRect(0, n * 42, rowW, 38), self,
                               @selector(selectAgent:), n, selected, rowName);
        NSString *sym = symbols[key] ?: @"dot.radiowaves.left.and.right";
        agentIconBadge(row, key, item[@"app"], sym, NSMakeRect(10, 7, 24, 24));
        NSTextField *name = caption(row, rowName, NSMakeRect(42, 9, rowW - 66, 19), 13,
                                    selected);
        name.textColor = NSColor.labelColor;
        if ([key isEqual:self.activeAgent]) {
            ARDynamicBox *halo = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(rowW - 22, 12, 14, 14)];
            halo.cornerRadius = 7;
            halo.bgColor = [NSColor.systemGreenColor colorWithAlphaComponent:0.22];
            [row addSubview:halo];
            ARDynamicBox *dot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(rowW - 18.5, 15.5, 7, 7)];
            dot.cornerRadius = 3.5;
            dot.bgColor = NSColor.systemGreenColor;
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
- (CGFloat)drawGettingStarted:(NSView *)view width:(CGFloat)width padding:(CGFloat)pad {
    CGFloat w=width-2*pad;
    ARDynamicBox *card=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(pad,78,w,96)];
    card.flippedCoords=YES;
    card.cornerRadius=11.0;
    card.bgColor=[arAccentBlue() colorWithAlphaComponent:0.065];
    card.borderColor=[arAccentBlue() colorWithAlphaComponent:0.20];
    card.borderWidth=1.0;
    card.identifier=@"gettingStarted";
    [view addSubview:card];
    caption(card,L(@"先试一次 · 无需授权，练习不会发送",@"Practice privately without permissions"),
        NSMakeRect(16,10,w-80,20),14.5,YES).textColor=NSColor.labelColor;
    BOOL copyOnly=getenv("AR_MANUAL_ONLY") || [self.selectedAgent[@"id"] isEqual:@"manual"];
    NSString *format=copyOnly
        ? L(@"%@ 框选 → 写意见 → ⌘↩ 复制",@"%@ to select → add a note → ⌘↩ to copy")
        : L(@"选对话 → %@ 框选并写意见 → ⌘↩ 发送",@"Choose a chat → %@ to annotate → ⌘↩ to send");
    NSString *hint=[NSString stringWithFormat:format,arCaptureShortcut()];
    NSTextField *help=caption(card,hint,NSMakeRect(16,32,w-52,17),11.5,NO);
    help.identifier=@"firstRunSteps";
    help.toolTip=hint;
    actionBtn(card,L(@"开始练习",@"Start Practice"),NSMakeRect(16,56,116,28),self,
        @selector(practiceCapture:),ARBtnTint,@"play.fill");
    actionBtn(card,L(@"从剪贴板开始",@"Use Clipboard"),NSMakeRect(140,56,144,28),self,
        @selector(pasteShot:),ARBtnSecondary,@"doc.on.clipboard");
    ARActionButton *skip=actionBtn(card,@"",NSMakeRect(w-34,8,24,24),self,
        @selector(dismissGettingStarted:),ARBtnGhost,@"xmark");
    skip.toolTip=L(@"关闭新手提示",@"Dismiss tips");
    skip.accessibilityLabel=skip.toolTip;
    return 184;
}
- (void)dismissGettingStarted:(id)sender {
    [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"ARWelcomeDismissed"];
    self.firstRunHint=NO;
    [self layoutDetailForSessions];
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
        @"opencode" : @"terminal.fill",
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

    BOOL copyOnly=getenv("AR_MANUAL_ONLY")!=NULL;
    CGFloat searchY=self.firstRunHint ? [self drawGettingStarted:v width:W padding:pad] : 84;
    if (copyOnly) {
        self.notice.stringValue=L(@"仅复制模式 · 不会投递给会话",@"Copy-only mode · no chat delivery");
        self.connect.hidden=YES;
    }
    if (manual || online) {
        ARCardView *infoCard = cardBox(v, NSMakeRect(pad, searchY, W - pad * 2, manual && !copyOnly ? 186 : 128));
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
        NSString *modeBadge = arLocalizedAgentMode(agent);
        if (modeBadge.length) {
            pillBadge(infoCard, modeBadge, NSMakeRect(20, 92, 240, 22), arAgentTint(key),
                      [arAgentTint(key) colorWithAlphaComponent:0.12]);
        }
        if (manual && !copyOnly) {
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
        self.connect.enabled = !copyOnly;
        if (manual && !self.firstRunHint) {
            actionBtn(v,L(@"本地练习",@"Practice"),NSMakeRect(pad,searchY+202,114,30),self,
                @selector(practiceCapture:),ARBtnTint,@"play.fill");
            actionBtn(v,L(@"从剪贴板开始",@"Use Clipboard"),NSMakeRect(pad+124,searchY+202,150,30),self,
                @selector(pasteShot:),ARBtnSecondary,@"doc.on.clipboard");
        }
        return;
    }
    CGFloat rightX = W - pad;
    BOOL canNewChat = self.selectedAgent[@"supports_new_chat"]
                          ? [self.selectedAgent[@"supports_new_chat"] boolValue]
                          : ![key isEqual:@"t3"];
    if (canNewChat) {
        rightX -= 98;
        actionBtn(v, L(@"新对话", @"New Chat"), NSMakeRect(rightX, 31, 98, 28), self,
                  @selector(newClientSession:), ARBtnSecondary, @"plus");
    }
    BOOL canSidInput = self.selectedAgent[@"supports_session_input"]
                           ? [self.selectedAgent[@"supports_session_input"] boolValue]
                           : [key isEqual:@"gemini"];
    if (canSidInput) {
        rightX -= 108;
        actionBtn(v, L(@"指定会话", @"Session ID"), NSMakeRect(rightX, 31, 100, 28), self,
                  @selector(geminiSession:), ARBtnSecondary, @"number");
    }
    BOOL canMcp = self.selectedAgent[@"supports_mcp"]
                      ? [self.selectedAgent[@"supports_mcp"] boolValue]
                      : [@[ @"claude", @"codex", @"cursor", @"gemini", @"windsurf", @"opencode" ] containsObject:key];
    if (canMcp) {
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
        if (connected) {
            CGFloat bw2 = arUseEnglish() ? 80 : 76;
            rightX -= (bw2 + 8);
            NSColor *okGreen = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0],
                                              [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]);
            pillBadge(v, L(@"MCP 已接入", @"MCP Ready"), NSMakeRect(rightX, 35, bw2, 20),
                      okGreen, [okGreen colorWithAlphaComponent:0.13]);
        }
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
    CGFloat listH = MAX(140, footY - listTop - 12);
    self.conversations = scroller(v, NSMakeRect(pad, listTop, W - pad * 2, listH));
    if (reload) {
        self.notice.stringValue = L(@"正在读取最近对话…", @"Loading recent chats…");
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
    NSString *modeStr = arLocalizedAgentMode(self.selectedAgent);
    if (!modeStr.length) modeStr = L(@"对话列表", @"Conversations");
    self.notice.textColor = NSColor.secondaryLabelColor;
    self.notice.stringValue = arUseEnglish()
        ? [NSString stringWithFormat:@"%@ · %@ · Double-click to bind",
                                     modeStr, arPlural((NSInteger)count, @"chat", @"chats")]
        : [NSString stringWithFormat:@"%@ · %lu 个对话 · 双击可直接绑定",
                                     modeStr, (unsigned long)count];
}
- (void)controlTextDidBeginEditing:(NSNotification *)note {
    if (note.object == self.search && self.searchBar) {
        self.searchBar.focused = YES;
        [self.searchBar setNeedsDisplay:YES];
    } else if (note.object == self.historySearch && self.historySearchBar) {
        self.historySearchBar.focused = YES;
        [self.historySearchBar setNeedsDisplay:YES];
    } else if (note.object == self.activeField) {
        if (self.composeFieldBox) self.composeFieldBox.focused = YES;
        if (self.recordingFieldBox) self.recordingFieldBox.focused = YES;
    } else if (note.object == self.verifyRejectField && self.verifyRejectBox) {
        self.verifyRejectBox.focused = YES;
    } else if (note.object == self.quickNoteField && self.quickNoteFieldBox) {
        self.quickNoteFieldBox.focused = YES;
    }
}
- (void)controlTextDidEndEditing:(NSNotification *)note {
    if (note.object == self.search && self.searchBar) {
        self.searchBar.focused = NO;
        [self.searchBar setNeedsDisplay:YES];
    } else if (note.object == self.historySearch && self.historySearchBar) {
        self.historySearchBar.focused = NO;
        [self.historySearchBar setNeedsDisplay:YES];
    } else if (note.object == self.activeField) {
        if (self.composeFieldBox) self.composeFieldBox.focused = NO;
        if (self.recordingFieldBox) self.recordingFieldBox.focused = NO;
    } else if (note.object == self.verifyRejectField && self.verifyRejectBox) {
        self.verifyRejectBox.focused = NO;
    } else if (note.object == self.quickNoteField && self.quickNoteFieldBox) {
        self.quickNoteFieldBox.focused = NO;
    }
}
- (void)controlTextDidChange:(NSNotification *)note {
    if (note.object == self.activeField && self.composeValLabel) {
        self.composeValLabel.stringValue = @"";
        [self scheduleDraft];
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
static NSString *arDeliveryNoticeForSession(NSDictionary *item) {
    if (!item) return @"";
    if ([item[@"settled"] boolValue]) return L(@"发送后继续已结束的对话",@"Continue this settled chat");
    if ([item[@"live_tty"] length]) return L(@"发送至当前运行的会话，关闭后需重新选择",@"Send to this running session. Reselect if closed.");
    if ([item[@"surface"] isEqual:@"gui_http"]) return L(@"通过本地服务排队，等待处理",@"Queue on the local service");
    if ([item[@"source"] isEqual:@"t3"]) return L(@"通过原应用发送到此对话",@"Send through the original host");
    if ([item[@"delivery_mode"] isEqual:@"queue_or_resume"] || [item[@"route_agent"] isEqual:@"codex"])
        return L(@"优先加入对话队列，不支持时可能打开终端续接",@"Queue first. May open a terminal if unsupported.");
    return L(@"续接指定对话，可能打开终端",@"Resume this chat. A terminal may open.");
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

    NSRect convF = self.conversations.frame;
    CGFloat baseTop = NSMaxY(self.searchBar.frame) + 12.0;
    CGFloat footY = self.detail.bounds.size.height - 64.0;
    self.conversations.frame = NSMakeRect(convF.origin.x, baseTop, convF.size.width, MAX(140, footY - baseTop - 12.0));
    CGFloat topY = 0;

    // Partition into pinned first, then unpinned (preserving recency within each bucket)
    NSMutableArray<NSDictionary *> *pinnedList = [NSMutableArray array];
    NSMutableArray<NSDictionary *> *regularList = [NSMutableArray array];
    NSInteger rawIdx = 0;
    for (NSDictionary *item in self.sessions) {
        NSInteger origTag = rawIdx++;
        NSString *route = [item[@"route_agent"] length]
                              ? item[@"route_agent"]
                              : ([item[@"source"] isEqual:@"t3"] ? @"t3" : self.selectedAgent[@"id"]);
        NSString *provider = item[@"provider"] ?: @"";
        NSString *branch = item[@"branch"] ?: @"";
        NSString *host = item[@"host"] ?: @"";
        NSString *surfLbl = item[@"surface_label"] ?: @"";
        NSString *hostBadge = item[@"host_badge"] ?: @"";
        NSString *text = [NSString stringWithFormat:@"%@ %@ %@ %@ %@ %@ %@ %@ %@", item[@"title"] ?: @"",
                                                    item[@"project"] ?: @"", item[@"id"] ?: @"",
                                                    route, provider, branch, host, surfLbl, hostBadge];
        if (q.length && ![text localizedCaseInsensitiveContainsString:q] && ![item[@"history_id"] localizedCaseInsensitiveContainsString:q])
            continue;
        NSString *pinID=item[@"history_id"] ?: item[@"id"] ?: @"";
        NSString *pinKey=[NSString stringWithFormat:@"%@::%@", route ?: @"", pinID];
        NSString *liveKey=[NSString stringWithFormat:@"%@::%@", route ?: @"", item[@"id"] ?: @""];
        if (item[@"history_id"] && arIsSessionPinned(liveKey)) pinKey=liveKey;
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
        NSString *route = [item[@"route_agent"] length]
                              ? item[@"route_agent"]
                              : (hosted ? @"t3" : self.selectedAgent[@"id"]);
        NSString *provider = item[@"provider"] ?: @"";
        NSString *branch = item[@"branch"] ?: @"";
        NSString *host = item[@"host"] ?: @"";
        NSString *surface = item[@"surface"] ?: @"";
        BOOL isLiveTui = [item[@"live_tty"] length] > 0 || [surface isEqual:@"tui_live"];
        BOOL isLiveGui = [surface isEqual:@"gui_http"];
        BOOL isLive = isLiveTui || isLiveGui;
        BOOL active = [self.activeAgent isEqual:route] && ([self.activeSession isEqual:item[@"id"]] || [self.activeSession isEqual:item[@"history_id"]]);
        BOOL chosenRow = [self.chosen isEqual:item];
        BOOL isPinned = arIsSessionPinned(pinKey);
        ARRow *r = choiceRow(doc, NSMakeRect(0, topY + n * 74, rowW, 66), self, @selector(selectSession:),
                             tag, chosenRow, item[@"title"]);
        r.cardStyle = YES;
        r.doubleAction = @selector(bindClient:);

        NSString *timeStr = isLive ? @"" : relativeTimeText([item[@"updated_at"] doubleValue]);
        CGFloat rightReserve = (active ? 88 : (isLive ? 96 : (timeStr.length ? 98 : 20))) + 26 +
                               (active ? 0 : 24);
        caption(r, item[@"title"] ?: L(@"未命名", @"Untitled"),
                NSMakeRect(15, 11, rowW - rightReserve - 18, 20), 13.5, YES);

        // Pin / Favorite star toggle on top-right (legible in both Light & Dark)
        CGFloat rx = rowW - 14;
        NSImageSymbolConfiguration *starCfg =
            [NSImageSymbolConfiguration configurationWithPointSize:12.0 weight:NSFontWeightMedium];
        NSButton *pinBtn = [[NSButton alloc] initWithFrame:NSMakeRect(rx - 20, 11, 20, 20)];
        pinBtn.bordered = NO;
        pinBtn.title = @"";
        pinBtn.image = [[NSImage imageWithSystemSymbolName:isPinned ? @"star.fill" : @"star"
                                  accessibilityDescription:nil]
            imageWithSymbolConfiguration:starCfg];
        pinBtn.contentTintColor =
            isPinned ? [NSColor colorWithRed:0.961 green:0.620 blue:0.043 alpha:1.0]
                     : NSColor.secondaryLabelColor;
        pinBtn.alphaValue = isPinned ? 1.0 : 0.62;
        pinBtn.identifier = pinKey;
        pinBtn.target = self;
        pinBtn.action = @selector(togglePinSession:);
        pinBtn.toolTip = isPinned ? L(@"取消置顶", @"Unpin chat") : L(@"置顶常用对话", @"Pin chat to top");
        [r addSubview:pinBtn];
        rx -= 24;

        NSColor *aaGreen = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0],
                                          [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]);
        if (active) {
            ARDynamicBox *accentRail = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(2, 12, 3, 42)];
            accentRail.cornerRadius = 1.5;
            accentRail.bgColor = arAccentBlue();
            [r addSubview:accentRail];
            NSString *actLbl = L(@"● 使用中", @"● Active");
            CGFloat aw = arMeasurePillWidth(actLbl, 66.0);
            pillBadge(r, actLbl, NSMakeRect(rx - aw, 11, aw, 20),
                      arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.14]);
        } else {
            if (isLive) {
                NSString *liveLbl = L(@"● 在线", @"● Online");
                CGFloat lw = arMeasurePillWidth(liveLbl, 64.0);
                ARPillView *livePill =
                    pillBadge(r, liveLbl, NSMakeRect(rx - lw, 11, lw, 20),
                              aaGreen, [aaGreen colorWithAlphaComponent:0.13]);
                livePill.identifier = @"rightMeta";
            } else if (timeStr.length) {
                NSTextField *tLbl = caption(r, timeStr, NSMakeRect(rx - 80, 13.5, 80, 16), 11.5, NO);
                tLbl.font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightRegular];
                tLbl.textColor = NSColor.tertiaryLabelColor;
                tLbl.alignment = NSTextAlignmentRight;
                tLbl.identifier = @"rightMeta";
            }
        }

        // Clean borderless metadata row: Project path first -> surface/host/branch tag -> subtle inline ID
        CGFloat mx = 15;
        CGFloat chipY = 37;
        NSString *rawProj = item[@"project"] ?: @"";
        NSString *tail = ([route isEqual:@"agy"] && !isLiveTui)
                             ? L(@"独立 agy · 发送前选目录", @"Standalone agy")
                             : (rawProj.length ? [rawProj stringByAbbreviatingWithTildeInPath] : @"");
        if (tail.length) {
            NSFont *pf = [NSFont systemFontOfSize:11.5 weight:NSFontWeightRegular];
            CGFloat maxProjW = MIN(rowW - 210, MAX(110, ceil([tail sizeWithAttributes:@{NSFontAttributeName : pf}].width) + 4));
            NSTextField *projLbl = caption(r, tail, NSMakeRect(mx, chipY + 1, maxProjW, 17), 11.5, NO);
            projLbl.textColor = NSColor.secondaryLabelColor;
            mx += maxProjW + 8;
        }
        if (!isLive && !hosted && mx < rowW-100) {
            NSString *status = [item[@"needs_project_pick"] boolValue] ? L(@"选目录续接",@"Pick folder") : L(@"可续接",@"Resume");
            pillBadge(r,status,NSMakeRect(mx,chipY,78,18),NSColor.secondaryLabelColor,arSubtleSurface());
            mx+=84;
        }
        if (branch.length && !host.length && mx < rowW - 110) {
            CGFloat bw = MIN(140, ceil([branch sizeWithAttributes:@{NSFontAttributeName : tagChipFont}].width) + 28);
            NSColor *bTint = arBranchIndigo();
            ARPillView *bChip = pillBadge(r, branch, NSMakeRect(mx, chipY, bw, 18), bTint,
                                          [bTint colorWithAlphaComponent:0.11]);
            bChip.symbolName = @"arrow.triangle.branch";
            bChip.font = tagChipFont;
            bChip.radius = 5.5;
            mx += bw + 6;
        }
        NSString *hostBadge = item[@"host_badge"] ?: @"";
        if (!hostBadge.length && hosted) {
            hostBadge = provider.length ? [NSString stringWithFormat:@"T3 · %@", provider] : @"T3";
            if ([item[@"settled"] boolValue])
                hostBadge = [hostBadge stringByAppendingString:L(@" · 已结束", @" · Settled")];
        } else if (hostBadge.length && arUseEnglish() && [hostBadge hasSuffix:@" · 已结束"]) {
            hostBadge = [[hostBadge substringToIndex:hostBadge.length - 6] stringByAppendingString:@" · Settled"];
        }
        if (hostBadge.length && mx < rowW - 100) {
            CGFloat pw = MIN(145, ceil([hostBadge sizeWithAttributes:@{NSFontAttributeName : tagChipFont}].width) + 14);
            ARPillView *pChip = pillBadge(r, hostBadge, NSMakeRect(mx, chipY, pw, 18),
                                          arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.10]);
            pChip.font = tagChipFont;
            pChip.radius = 5.5;
            mx += pw + 6;
        }
        NSString *sid = item[@"id"] ?: @"";
        NSString *shortID =
            [sid hasPrefix:@"live-tty:"]
                ? [[sid substringFromIndex:9].lastPathComponent componentsSeparatedByString:@"#"].firstObject
                : [sid substringFromIndex:sid.length > 8 ? sid.length - 8 : 0];
        if (shortID.length && mx < rowW - 56) {
            NSTextField *idLbl = caption(r, shortID, NSMakeRect(mx + 2, chipY + 1.5, rowW - mx - 18, 16), 10.5, NO);
            idLbl.font = monoChipFont;
            idLbl.textColor = NSColor.tertiaryLabelColor;
        }
        r.toolTip = [NSString stringWithFormat:@"%@\n%@",arDeliveryNoticeForSession(item),text];
        n++;
    }
    self.filteredSessions = visibleItems;
    CGFloat extraH = 14;
    if (ordered.count > renderCount) {
        NSUInteger rem = ordered.count - renderCount;
        ARActionButton *moreBtn = actionBtn(
            doc,
            [NSString stringWithFormat:L(@"显示更多对话 (剩余 %lu 条)", @"Show More (%lu remaining)"),
                                       (unsigned long)rem],
            NSMakeRect((rowW - 210) * 0.5, topY + n * 74 + 6, 210, 30), self,
            @selector(showMoreSessions:), ARBtnSecondary, @"chevron.down");
        moreBtn.cornerRadius = 8;
        extraH = 48;
    }
    doc.frame = NSMakeRect(0, 0, listW, MAX(self.conversations.bounds.size.height, topY + n * 74 + extraH));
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
    self.notice.stringValue = arDeliveryNoticeForSession(self.chosen);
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
    panel.prompt = L(@"选择项目", @"Choose Project");
    panel.message = L(@"选择允许 Agent 操作的项目目录", @"Select a project folder for the agent");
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
    NSAlert *a = arMakeAlert();
    a.messageText = L(@"接收批注的 Gemini 会话", @"Gemini Session for Annotations");
    NSTextField *field = [[NSTextField alloc] initWithFrame:NSMakeRect(0, 0, 342, 25)];
    field.placeholderString = L(@"会话 ID", @"Session ID");
    a.accessoryView = field;
    a.window.initialFirstResponder = field;
    [a addButtonWithTitle:L(@"选择工作目录", @"Choose Folder")];
    [a addButtonWithTitle:L(@"取消", @"Cancel")];
    if ([a runModal] != NSAlertFirstButtonReturn)
        return;
    NSString *sid = [field.stringValue
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (!sid.length || [sid.lowercaseString isEqual:@"latest"]) {
        self.notice.stringValue = L(@"请提供具体会话的编号", @"Please enter a specific session ID");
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
    BOOL isLiveAgy = [self.chosen[@"live_tty"] length] > 0 || [self.chosen[@"surface"] isEqual:@"tui_live"];
    BOOL needsProj = self.chosen[@"needs_project_pick"]
                         ? [self.chosen[@"needs_project_pick"] boolValue]
                         : ([self.selectedAgent[@"id"] isEqual:@"agy"] && ![self.chosen[@"source"] isEqual:@"t3"] && !isLiveAgy);
    if (needsProj) {
        folder = self.folder ?: [self chooseProject];
        if (!folder)
            return;
    }
    [self applyReceiver:folder session:self.chosen[@"id"] ?: @""];
}
- (void)applyReceiver:(NSString *)folder session:(NSString *)session {
    if (self.sending || self.busy || self.recSession || getenv("AR_MANUAL_ONLY"))
        return;
    self.loadID++;
    self.receiverGeneration++;
    self.binding = YES;
    self.search.enabled = NO;
    self.connect.enabled = NO;
    self.notice.stringValue = L(@"正在连接…", @"Connecting…");
    self.notice.textColor = NSColor.secondaryLabelColor;
    NSString *route = self.selectedAgent[@"id"];
    if (session.length && [self.chosen[@"id"] isEqual:session]) {
        if ([self.chosen[@"route_agent"] length])
            route = self.chosen[@"route_agent"];
        else if ([self.chosen[@"source"] isEqual:@"t3"])
            route = @"t3";
    }
    NSMutableDictionary *payload = [@{
        @"client" : @"bind",
        @"agent" : route,
        @"folder" : folder,
        @"session" : session,
    } mutableCopy];
    if (session.length && [self.chosen[@"id"] isEqual:session]) {
        if ([self.chosen[@"surface"] length]) payload[@"surface"] = self.chosen[@"surface"];
        if ([self.chosen[@"surface_label"] length]) payload[@"surface_label"] = self.chosen[@"surface_label"];
        if ([self.chosen[@"server_url"] length]) payload[@"server_url"] = self.chosen[@"server_url"];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:payload];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.binding = NO;
        self.search.enabled = YES;
        self.connect.enabled = self.chosen != nil || [self.selectedAgent[@"id"] isEqual:@"manual"] ||
                               [self.selectedAgent[@"id"] hasPrefix:@"online:"];
        if (!reply[@"target"]) {
            self.notice.stringValue = reply[@"error"] ?: L(@"连接失败，请重试", @"Connection failed. Try again.");
            self.notice.textColor = NSColor.systemRedColor;
            return;
        }
        if (![reply[@"target"] isEqual:[self currentDestination]]) self.lastSentMarkdown=nil;
        self.target = reply[@"target"];
        self.label = reply[@"label"];
        if (self.target.length && self.label.length)
            arRecordRecentReceiver(self.target, self.label, route, session, folder);
        arHaptic(NSHapticFeedbackPatternGeneric);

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
    NSString *requested=[sender isKindOfClass:NSString.class] ? sender : nil;
    self.selectedHistoryIndex = -1;
    if (requested.length) {
        self.historyFilter=0;
        self.historySearch.stringValue=@"";
    }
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
    [self clientRequest:@{@"client" : @"history", @"limit" : @100}
                   done:^(NSDictionary *reply) {
                     NSArray *fresh = reply[@"items"] ?: @[];
                     if (!requested.length && self.historyItems.count && [self.historyItems isEqualToArray:fresh] &&
                         self.selectedHistoryIndex < 0)
                         return;
                     NSString *openID =
                         (self.selectedHistoryIndex >= 0 &&
                          self.selectedHistoryIndex < (NSInteger)self.historyItems.count)
                             ? (self.historyItems[self.selectedHistoryIndex][@"id"] ?: @"")
                             : requested;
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
- (void)openHistorySource:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count ||
        sender.tag != self.selectedHistoryIndex) return;
    NSDictionary *item = self.historyItems[sender.tag];
    if ([item[@"id"] length] && [item[@"kind"] isEqual:@"document"] && [item[@"version"] integerValue]>0)
        [self openReviewFile:item[@"id"] version:item[@"version"]];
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

    ARActionButton *backBtn = actionBtn(v, L(@"返回", @"Back"), NSMakeRect(pad - 6, 28, 68, 28), self,
              @selector(backToHistoryList:), ARBtnGhost, @"chevron.left");
    backBtn.leadingAligned = YES;
    backBtn.toolTip = L(@"返回历史列表 (⌘[ / Esc)", @"Back to history list (⌘[ / Esc)");

    NSDictionary *lease = [item[@"lease"] isKindOfClass:NSDictionary.class] ? item[@"lease"] : nil;
    BOOL claimed = [lease[@"worker"] length] && [lease[@"expires"] doubleValue] > NSDate.date.timeIntervalSince1970;
    BOOL hasTarget = self.target.length > 0 && !getenv("AR_MANUAL_ONLY");
    BOOL uncertain = [item[@"delivery"] isEqual:@"uncertain"];
    BOOL missing = [item[@"attachment_missing"] boolValue];
    BOOL retryable = !missing && !claimed && ![item[@"tracked"] boolValue] && [item[@"batch"] length] &&
        (uncertain || [item[@"delivery"] isEqual:@"blocked"]);
    BOOL hasPrimaryBannerCTA = (missing && [item[@"kind"] isEqual:@"document"]) || retryable;

    BOOL canVerify = [item[@"can_verify"] boolValue] && !missing;
    CGFloat btnRight = W - pad;
    if (canVerify) {
        ARActionButton *verBtn =
            actionBtn(v, [item[@"verify_count"] integerValue]>1 ? L(@"批量验收",@"Review All") : L(@"验收对比", @"Verify"),
                      NSMakeRect(btnRight - 96, 28, 96, 28), self, @selector(verifyHistoryRow:),
                      hasPrimaryBannerCTA ? ARBtnSecondary : ARBtnPrimary, @"slider.horizontal.below.rectangle");
        verBtn.tag = idx;
        verBtn.toolTip = L(@"查看待验收意见，可多选通过或单独核对",
                           @"Check individual comments or approve selected items");
        btnRight -= 104;
    }

    ARActionButton *cpBtn =
        actionBtn(v, L(@"复制 MD", @"Copy MD"),
                  NSMakeRect(btnRight - 92, 28, 92, 28), self, @selector(copyHistoryRow:),
                  (canVerify || hasPrimaryBannerCTA) ? ARBtnSecondary : ARBtnPrimary, @"doc.on.doc");
    cpBtn.tag = idx;
    cpBtn.enabled=![item[@"status"] isEqual:@"transferred"] && ![item[@"status"] isEqual:@"returned"];
    cpBtn.identifier = @"copyBtn";
    btnRight -= 100;

    BOOL sameReceiver = hasTarget && [item[@"receiver_hash"] isEqual:arImageDigest([self.target dataUsingEncoding:NSUTF8StringEncoding])];
    BOOL choose = retryable && (!hasTarget || sameReceiver);
    ARActionButton *resendBtn =
        actionBtn(v, choose ? L(@"换对话", @"Switch") : (hasTarget && !sameReceiver ? L(@"转交", @"Move") : L(@"重发", @"Resend")),
                  NSMakeRect(btnRight - 76, 28, 76, 28), self, choose ? @selector(refreshCatalog:) : @selector(resendHistoryRow:),
                  ARBtnTint, choose ? nil : @"paperplane.fill");
    resendBtn.tag = idx;
    resendBtn.enabled = (hasTarget || choose) && !getenv("AR_MANUAL_ONLY") && ![item[@"delivery"] isEqual:@"sending"] &&
        ![item[@"status"] isEqual:@"transferred"] && ![item[@"status"] isEqual:@"returned"];
    resendBtn.toolTip = choose ? L(@"选择其他接收对话后，在这里转交", @"Pick another chat, then return here to transfer") :
        hasTarget ? [NSString stringWithFormat:L(@"发送给 %@", @"Send to %@"),self.label ?: @""] :
                    L(@"先选择接收对话", @"Select a chat first");
    if (missing) {
        resendBtn.enabled=NO;
        resendBtn.toolTip=L(@"附件缺失，请重新批注", @"Missing attachment. Annotate again.");
    }
    if (claimed) {
        resendBtn.title = L(@"收回", @"Recall");
        resendBtn.action = @selector(releaseHistoryWork:);
        resendBtn.symbolName = @"arrow.uturn.backward";
        resendBtn.enabled = YES;
        resendBtn.toolTip = L(@"结束当前领取，允许重新分派", @"End this claim before reassigning");
    }
    btnRight -= 82;

    ARActionButton *refBtn =
        actionBtn(v, @"", NSMakeRect(btnRight - 28, 28, 28, 28), self,
                  @selector(refreshHistoryWork:), ARBtnGhost, @"arrow.triangle.2.circlepath");
    refBtn.toolTip = L(@"刷新状态 (⌘R)", @"Refresh status (⌘R)");
    btnRight -= 36;

    ARActionButton *delBtn =
        actionBtn(v, @"", NSMakeRect(btnRight - 28, 28, 28, 28), self, @selector(deleteHistoryRow:),
                  ARBtnGhost, @"trash");
    delBtn.tag = idx;
    delBtn.enabled = !claimed && ![item[@"retention"][@"state"] isEqual:@"active"];
    delBtn.toolTip = L(@"删除这条历史记录", @"Delete this history item");
    btnRight -= 36;

    NSString *title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
    CGFloat titleX = pad + 68;
    NSTextField *dtTitle =
        caption(v, title, NSMakeRect(titleX, 26, MAX(80, btnRight - titleX - 4), 24), 17.5, YES);
    dtTitle.font = [NSFont systemFontOfSize:17.5 weight:NSFontWeightBold];

    NSMutableArray *meta = [NSMutableArray array];
    if (claimed) {
        NSInteger minutes = MAX(1,(NSInteger)ceil(([lease[@"expires"] doubleValue] - NSDate.date.timeIntervalSince1970) / 60.0));
        [meta addObject:[NSString stringWithFormat:L(@"%@ 已领取 · 剩余 %ld 分钟", @"Claimed by %@ · %ld min left"), lease[@"worker"], (long)minutes]];
    } else if ([item[@"tracked"] boolValue]) {
        [meta addObject:L(@"等待重新领取", @"Awaiting pickup")];
    }
    if ([item[@"agent"] length] && ![item[@"agent"] isEqual:lease[@"worker"]])
        [meta addObject:item[@"receiver_label"] ?: item[@"agent"]];
    NSInteger shots = [item[@"shot_count"] integerValue];
    NSInteger recs = [item[@"rec_count"] integerValue];
    if (shots > 0)
        [meta addObject:arUseEnglish()
                            ? arPlural(shots, @"screenshot", @"screenshots")
                            : [NSString stringWithFormat:@"%ld 张截图", (long)shots]];
    if (recs > 0)
        [meta addObject:arUseEnglish()
                            ? arPlural(recs, @"recording", @"recordings")
                            : [NSString stringWithFormat:@"%ld 段录屏", (long)recs]];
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
    caption(v, [meta componentsJoinedByString:@" · "], NSMakeRect(titleX, 52, W - titleX - pad, 17),
            12, NO);

    CGFloat listH = MAX(160, H - 96);
    NSScrollView *scroll = scroller(v, NSMakeRect(pad, 84, W - pad * 2, listH));
    self.historyScroll = scroll;
    NSView *doc = scroll.documentView;
    CGFloat cardW = W - pad * 2;
    CGFloat y = 4;

    NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.745 green:0.345 blue:0.025 alpha:1.0],
                                      [NSColor colorWithRed:0.992 green:0.765 blue:0.220 alpha:1.0]);
    NSColor *aaRed = arDynamicColor([NSColor colorWithRed:0.780 green:0.150 blue:0.150 alpha:1.0],
                                    [NSColor colorWithRed:1.000 green:0.440 blue:0.400 alpha:1.0]);
    NSColor *aaGreen = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0],
                                      [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]);

    if (missing) {
        BOOL file=[item[@"kind"] isEqual:@"document"];
        ARDynamicBox *card=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(0,y,cardW,68)];
        card.flippedCoords=YES;
        card.cornerRadius=11.0;
        card.bgColor=[NSColor.systemOrangeColor colorWithAlphaComponent:0.085];
        card.borderColor=[NSColor.systemOrangeColor colorWithAlphaComponent:0.28];
        card.borderWidth=1.0;
        [doc addSubview:card];
        iconBadge(card, @"doc.badge.ellipsis", aaAmber, NSMakeRect(14, 18, 32, 32));
        CGFloat w=cardW-(file ? 196 : 68);
        caption(card,L(@"附件缺失，已停止重发",@"Attachment missing. Resend paused."),
            NSMakeRect(56,12,w,20),13,YES).textColor=aaAmber;
        caption(card,L(@"请核对内容并重新批注。原意见仍保存在下方。",@"Check the source and annotate again. Your notes are below."),
            NSMakeRect(56,35,w,19),12,NO);
        if (file) {
            ARActionButton *open=actionBtn(card,L(@"打开文件",@"Open File"),NSMakeRect(cardW-134,19,120,30),
                self,@selector(openHistorySource:), ARBtnPrimary,@"doc");
            open.identifier=@"openMissingSource";
            open.cornerRadius=8.0;
            open.tag=idx;
        }
        y+=78;
    } else if (retryable) {
        BOOL blocked = [item[@"delivery"] isEqual:@"blocked"];
        NSColor *tint = blocked ? aaRed : aaAmber;
        NSColor *baseCol = blocked ? NSColor.systemRedColor : NSColor.systemOrangeColor;
        ARDynamicBox *card=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(0,y,cardW,68)];
        card.flippedCoords=YES;
        card.cornerRadius=11.0;
        card.bgColor=[baseCol colorWithAlphaComponent:0.085];
        card.borderColor=[baseCol colorWithAlphaComponent:0.28];
        card.borderWidth=1.0;
        [doc addSubview:card];
        iconBadge(card, blocked ? @"wifi.slash" : @"questionmark.circle.fill", tint, NSMakeRect(14, 18, 32, 32));
        NSString *bTitle = uncertain ? L(@"结果未知，先检查原对话", @"Check whether the original chat received this")
                                     : L(@"未发出，连接恢复后可重试", @"Not sent. Retry after reconnecting.");
        caption(card,bTitle,NSMakeRect(56,12,cardW-206,20),13,YES).textColor=tint;
        NSString *hint=[item[@"delivery_error"] length] ? item[@"delivery_error"] :
            L(@"重试只发回原对话，保留原批次。", @"Retry keeps the same chat and batch.");
        caption(card,hint,NSMakeRect(56,35,cardW-206,19),12,NO).toolTip=hint;
        ARActionButton *retry=actionBtn(card, uncertain ? L(@"检查后重试", @"Check & Retry") : L(@"重试原对话", @"Retry Original"),
            NSMakeRect(cardW-138,19,124,30),self,@selector(retryOriginal:),ARBtnPrimary,@"arrow.clockwise");
        retry.identifier=@"retryOriginal";
        retry.cornerRadius=8.0;
        retry.tag=idx;
        retry.enabled=!self.sending && !getenv("AR_MANUAL_ONLY");
        y+=78;
    } else if ([item[@"delivery"] isEqual:@"received"] && !claimed && ![item[@"tracked"] boolValue]) {
        ARDynamicBox *okCard=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(0,y,cardW,44)];
        okCard.flippedCoords=YES;
        okCard.cornerRadius=10.0;
        okCard.bgColor=[NSColor.systemGreenColor colorWithAlphaComponent:0.085];
        okCard.borderColor=[NSColor.systemGreenColor colorWithAlphaComponent:0.26];
        okCard.borderWidth=1.0;
        [doc addSubview:okCard];
        iconBadge(okCard, @"checkmark.circle.fill", aaGreen, NSMakeRect(12, 10, 24, 24));
        NSTextField *confirmed=caption(okCard,L(@"已收到这批批注，等待处理结果", @"Feedback received. Waiting for the result."),
            NSMakeRect(44,12,cardW-56,20),13,YES);
        confirmed.identifier=@"receiptConfirmed";
        confirmed.textColor=aaGreen;
        y+=54;
    }

    NSDictionary *retention = item[@"retention"];
    if (retention) {
        NSString *state = retention[@"state"];
        NSString *reason;
        if (missing || retryable) {
            reason = L(@"已保留记录 · 等待重试或手动清理", @"Kept locally · Ready to retry or clean manually");
        } else if ([state isEqual:@"active"])
            reason = L(@"任务正在处理，暂时无法清理", @"Protected while work is in progress");
        else if ([state isEqual:@"pending"])
            reason = L(@"仍有待处理事项，自动清理会跳过", @"Pending work is skipped by auto-cleanup");
        else if ([state isEqual:@"scheduled"]) {
            NSDate *eligible = [NSDate dateWithTimeIntervalSince1970:[retention[@"eligible_at"] doubleValue]];
            NSString *date = [NSDateFormatter localizedStringFromDate:eligible dateStyle:NSDateFormatterMediumStyle timeStyle:NSDateFormatterShortStyle];
            reason = [NSString stringWithFormat:L(@"预计 %@ 后自动清理", @"Eligible for cleanup after %@"), date];
        } else
            reason = L(@"不会自动清理", @"Auto-cleanup is off for this record");
        NSString *project = item[@"project"];
        if (project.length) {
            BOOL protectedActive = !missing && !retryable && [state isEqual:@"active"];
            NSString *cleanLbl = protectedActive ? L(@"管理项目缓存…", @"Manage Cache…")
                                                 : L(@"清理此项目…", @"Clean Project…");
            ARActionButton *clear = actionBtn(doc, cleanLbl,
                NSMakeRect(cardW - 147, y, 147, 26), self, @selector(clearHistoryProject:),
                protectedActive ? ARBtnSubtle : ARBtnSecondary, @"folder");
            clear.enabled = !self.pruningStorage;
            clear.identifier = project;
            clear.toolTip = protectedActive
                ? L(@"仅清理该项目下已结束的其他记录，受保护任务会自动跳过", @"Cleans eligible older records for this project; active tasks stay protected")
                : project;
            reason = [NSString stringWithFormat:@"%@ · %@", reason, project.lastPathComponent];
        }
        NSTextField *privacy = caption(doc,reason,NSMakeRect(2,y+3,cardW-(project.length ? 158 : 4),20),12,NO);
        privacy.toolTip = reason;
        y += 36;
    }

    NSArray *entries = [item[@"entries"] isKindOfClass:NSArray.class] ? item[@"entries"] : @[];
    NSInteger num = 1;
    NSDictionary *progressLabels = @{
        @"received":L(@"已领取",@"Received"), @"working":L(@"处理中",@"Working"),
        @"question":L(@"需要确认",@"Question"), @"failed":L(@"失败",@"Failed"),
        @"ready":L(@"已处理",@"Ready")
    };
    for (NSDictionary *entry in entries) {
        BOOL isRec = [entry[@"type"] isEqual:@"recording"];
        NSString *progressKey = entry[@"progress"] ?: @"";
        NSString *replyText = [entry[@"reply"] isKindOfClass:NSString.class] ? entry[@"reply"] : @"";
        NSString *noteText = entry[@"text"] ?: @"";
        NSString *ctx = entry[@"context"] ?: @"";
        if ([entry[@"source_label"] length]) ctx=ctx.length ? [NSString stringWithFormat:@"%@ · %@",entry[@"source_label"],ctx] : entry[@"source_label"];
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
        CGFloat replyBoxH = 0;
        if (replyText.length) {
            NSRect rb = [replyText boundingRectWithSize:NSMakeSize(textW - 44, 240)
                                                options:NSStringDrawingUsesLineFragmentOrigin | NSStringDrawingUsesFontLeading
                                             attributes:@{NSFontAttributeName : [NSFont systemFontOfSize:12.5 weight:NSFontWeightMedium]}];
            replyBoxH = MAX(32.0, ceil(rb.size.height) + 16.0);
            cy += replyBoxH + 8;
        }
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
        CGFloat kbW = arMeasurePillWidth(kindBadge, isRec ? 110.0 : 88.0);
        ARPillView *kb = pillBadge(
            card, kindBadge, NSMakeRect(14, innerY + 2, kbW, 20),
            isRec ? NSColor.systemRedColor : arAccentBlue(),
            [(isRec ? NSColor.systemRedColor : arAccentBlue())
                colorWithAlphaComponent:0.13]);
        CGFloat ctxX = NSMaxX(kb.frame) + 8;
        if (progressKey.length && progressLabels[progressKey]) {
            NSString *pTxt = progressLabels[progressKey];
            NSColor *pCol = [progressKey isEqual:@"question"] ? aaAmber
                          : ([progressKey isEqual:@"failed"] ? aaRed
                          : ([progressKey isEqual:@"ready"] ? aaGreen : arAccentBlue()));
            CGFloat pw = arMeasurePillWidth(pTxt, 52.0);
            ARPillView *pp = pillBadge(card, pTxt, NSMakeRect(ctxX, innerY + 2, pw, 20),
                                       pCol, [pCol colorWithAlphaComponent:0.14]);
            ctxX = NSMaxX(pp.frame) + 8;
        }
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
        BOOL canAnswer = [progressKey isEqual:@"question"];
        if ([entry[@"comment_id"] length] && ([item[@"kind"] isEqual:@"desktop"] || canAnswer)) {
            BOOL done = [entry[@"status"] isEqual:@"accepted"];
            BOOL follow = [entry[@"follow_up"] length] > 0;
            ARActionButton *review = actionBtn(card, done ? L(@"已通过", @"Accepted") : follow ? L(@"已打回", @"Reopened") : L(@"验收", @"Verify"),
                NSMakeRect(rightBtnX - 86, innerY - 1, 86, 24), self, @selector(reviewSingleEntry:),
                canAnswer ? ARBtnWarning : ARBtnSecondary, @"checkmark.circle");
            if ([item[@"status"] isEqual:@"transferred"]) review.title=L(@"已转交",@"Moved");
            else if (canAnswer) { review.title = L(@"回复",@"Reply"); review.symbolName=@"arrowshape.turn.up.left"; }
            review.identifier = entry[@"comment_id"];
            review.enabled = ![item[@"status"] isEqual:@"transferred"] && !done && !follow && (canAnswer || ![item[@"tracked"] boolValue]);
            if (!review.enabled && !done && !follow && [item[@"tracked"] boolValue]) {
                review.toolTip = L(@"等待助手完成本批次后再验收", @"Available once the agent finishes this batch");
            }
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

        if (replyText.length && replyBoxH > 0) {
            ARDynamicBox *replyCard = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(14, innerY, textW, replyBoxH)];
            replyCard.flippedCoords = YES;
            replyCard.cornerRadius = 8.0;
            replyCard.bgColor = canAnswer ? [NSColor.systemOrangeColor colorWithAlphaComponent:0.09] : arSubtleSurface();
            replyCard.borderColor = canAnswer ? [NSColor.systemOrangeColor colorWithAlphaComponent:0.28] : arCardBorder();
            replyCard.borderWidth = 0.85;
            [card addSubview:replyCard];
            iconBadge(replyCard, canAnswer ? @"questionmark.bubble.fill" : @"text.bubble.fill",
                      canAnswer ? aaAmber : arAccentBlue(), NSMakeRect(8, floor((replyBoxH - 20) * 0.5), 20, 20));
            NSTextField *rLbl = [NSTextField wrappingLabelWithString:replyText];
            rLbl.frame = NSMakeRect(34, 8, textW - 44, replyBoxH - 16);
            rLbl.font = [NSFont systemFontOfSize:12.5 weight:NSFontWeightMedium];
            rLbl.textColor = canAnswer ? aaAmber : NSColor.labelColor;
            rLbl.selectable = YES;
            [replyCard addSubview:rLbl];
            innerY += replyBoxH + 8;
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

    NSArray *activities = [item[@"activity"] isKindOfClass:NSArray.class] ? item[@"activity"] : @[];
    if (activities.count) {
        caption(doc, L(@"处理记录", @"ACTIVITY"), NSMakeRect(4, y + 6, cardW - 8, 16), 11.5, YES)
            .textColor = NSColor.secondaryLabelColor;
        y += 28;
        NSDictionary *labels = @{
            @"transferred":L(@"已转交新会话",@"Transferred"),
            @"submitted":L(@"已提交",@"Submitted"), @"retry":L(@"重试投递",@"Retried"),
            @"claimed":L(@"已领取",@"Claimed"), @"received":L(@"已读",@"Received"),
            @"renewed":L(@"延长处理时间",@"Renewed"), @"expired":L(@"领取到期",@"Expired"),
            @"released":L(@"用户已收回",@"Recalled"), @"handback":L(@"已交回",@"Handed back"),
            @"reassigned":L(@"重新分派",@"Reassigned"), @"superseded":L(@"原批次已结束",@"Superseded"),
            @"working":L(@"处理中",@"Working"), @"question":L(@"提问",@"Question"), @"answer":L(@"回复",@"Reply"),
            @"failed":L(@"处理失败",@"Failed"), @"ready":L(@"已处理",@"Ready"), @"verified":L(@"已对比",@"Compared"),
            @"completed":L(@"处理完成",@"Completed"), @"revision":L(@"已交付修订",@"Revised"),
            @"accepted":L(@"已通过",@"Accepted"), @"rejected":L(@"已打回",@"Rejected"), @"reopened":L(@"重新打开",@"Reopened"),
            @"delivery_received":L(@"已确认收到批注",@"Receipt confirmed"),
            @"delivery_queued":L(@"已排队",@"Queued"), @"delivery_sent":L(@"已投递",@"Sent"), @"delivery_launched":L(@"已启动接收程序",@"Launched"),
            @"delivery_blocked":L(@"未发出",@"Blocked"), @"delivery_uncertain":L(@"待确认投递",@"Check delivery")
        };
        NSArray *revActs = [activities.reverseObjectEnumerator allObjects];
        // Pre-measure timeline card height
        CGFloat tlY = 14.0;
        NSMutableArray<NSNumber *> *rowHeights = [NSMutableArray array];
        for (NSDictionary *event in revActs) {
            CGFloat rh = 22.0;
            if ([event[@"message"] length]) {
                NSRect mb = [event[@"message"] boundingRectWithSize:NSMakeSize(cardW - 56, 200)
                                                            options:NSStringDrawingUsesLineFragmentOrigin | NSStringDrawingUsesFontLeading
                                                         attributes:@{NSFontAttributeName : [NSFont systemFontOfSize:12.5]}];
                rh += MAX(20.0, ceil(mb.size.height) + 6.0);
            }
            [rowHeights addObject:@(rh)];
            tlY += rh + 8.0;
        }
        CGFloat tlH = tlY + 6.0;
        ARCardView *tlCard = cardBox(doc, NSMakeRect(0, y, cardW, tlH));
        tlCard.cornerRadius = 12.0;
        if (revActs.count > 1) {
            CGFloat firstDotY = 23.0;
            CGFloat lastDotY = tlH - 22.0;
            ARDynamicBox *rail = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(20.5, firstDotY, 1.5, MAX(8.0, lastDotY - firstDotY))];
            rail.bgColor = arHairlineColor();
            [tlCard addSubview:rail];
        }
        CGFloat curY = 14.0;
        for (NSUInteger ei = 0; ei < revActs.count; ei++) {
            NSDictionary *event = revActs[ei];
            NSString *action = event[@"action"] ?: @"";
            NSColor *dotCol = arAccentBlue();
            if ([action isEqual:@"question"] || [action isEqual:@"retry"] || [action isEqual:@"delivery_uncertain"])
                dotCol = aaAmber;
            else if ([action isEqual:@"failed"] || [action isEqual:@"delivery_blocked"] || [action isEqual:@"rejected"])
                dotCol = aaRed;
            else if ([action isEqual:@"accepted"] || [action isEqual:@"completed"] || [action isEqual:@"ready"] || [action isEqual:@"delivery_received"])
                dotCol = aaGreen;

            ARDynamicBox *dot = [[ARDynamicBox alloc] initWithFrame:NSMakeRect(17.5, curY + 5.5, 7.5, 7.5)];
            dot.cornerRadius = 3.75;
            dot.bgColor = dotCol;
            [tlCard addSubview:dot];

            NSMutableArray *parts = [NSMutableArray array];
            if ([event[@"actor"] length]) [parts addObject:event[@"actor"]];
            if ([event[@"comment_id"] length]) {
                NSInteger pos = 1;
                for (NSDictionary *entry in entries) {
                    if ([entry[@"comment_id"] isEqual:event[@"comment_id"]]) {
                        [parts addObject:[NSString stringWithFormat:@"#%ld", (long)pos]];
                        break;
                    }
                    pos++;
                }
            }
            [parts addObject:labels[action] ?: action];
            NSString *tText = relativeTimeText([event[@"at"] doubleValue]) ?: @"";
            NSTextField *actLbl = caption(tlCard, [parts componentsJoinedByString:@" · "],
                                          NSMakeRect(34, curY, cardW - 134, 19), 12.5, YES);
            actLbl.textColor = NSColor.labelColor;
            if (tText.length) {
                NSTextField *tmLbl = caption(tlCard, tText, NSMakeRect(cardW - 96, curY + 1, 80, 17), 11.5, NO);
                tmLbl.alignment = NSTextAlignmentRight;
                tmLbl.textColor = NSColor.tertiaryLabelColor;
            }
            CGFloat rh = [rowHeights[ei] doubleValue];
            if ([event[@"message"] length]) {
                NSTextField *msg = [NSTextField wrappingLabelWithString:event[@"message"]];
                msg.font = [NSFont systemFontOfSize:12.5];
                msg.textColor = NSColor.secondaryLabelColor;
                msg.selectable = YES;
                msg.frame = NSMakeRect(34, curY + 21, cardW - 50, rh - 21);
                [tlCard addSubview:msg];
            }
            curY += rh + 8.0;
        }
        y += tlH + 12.0;
    }
    if (!entries.count && !activities.count) {
        NSString *previewTxt = [item[@"preview"] isKindOfClass:NSString.class] ? item[@"preview"] : @"";
        if (previewTxt.length) {
            ARCardView *sumCard = cardBox(doc, NSMakeRect(0, y + 4, cardW, 74));
            sumCard.cornerRadius = 12;
            pillBadge(sumCard, L(@"批注摘要", @"Summary"), NSMakeRect(14, 12, 68, 20),
                      arAccentBlue(), [arAccentBlue() colorWithAlphaComponent:0.13]);
            NSTextField *pl = [NSTextField wrappingLabelWithString:previewTxt];
            pl.frame = NSMakeRect(14, 40, cardW - 28, 24);
            pl.font = [NSFont systemFontOfSize:13.0 weight:NSFontWeightMedium];
            pl.textColor = NSColor.labelColor;
            pl.selectable = YES;
            [sumCard addSubview:pl];
            y += 90;
        } else {
            ARCardView *emptyCard = cardBox(doc, NSMakeRect(0, y + 12, cardW, 118));
            iconBadge(emptyCard, @"doc.text", NSColor.secondaryLabelColor,
                      NSMakeRect(floor((cardW - 34) * 0.5), 22, 34, 34));
            NSTextField *el = caption(emptyCard, L(@"该记录暂无明细内容", @"No detailed items found"),
                                      NSMakeRect(20, 68, cardW - 40, 20), 13.5, NO);
            el.alignment = NSTextAlignmentCenter;
            y += 140;
        }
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
            L(@"查看历史截图、录屏批次，支持重发或复制 Markdown",
              @"Browse sent batches, inspect captures, resend, or copy Markdown"),
            NSMakeRect(pad + 42, 52, W - pad * 2 - 140, 17), 12, NO);
    actionBtn(v, L(@"刷新", @"Refresh"), NSMakeRect(W - pad - 80, 31, 80, 28), self,
              @selector(showHistory:), ARBtnSubtle, @"arrow.clockwise");

    // Unified Craft segmented pill bar (high-contrast active pill in both Light & Dark)
    CGFloat segW = 248.0;
    NSArray<NSString *> *segLabels = @[ L(@"全部", @"All"), L(@"处理中", @"Active"),
                                        L(@"待验收", @"Verify"), L(@"已通过", @"Done") ];
    ARSegmentedControl *segBar = [ARSegmentedControl
        segmentedWithLabels:segLabels
                      frame:NSMakeRect(W - pad - segW, 85, segW, 32)
                     target:self
                     action:@selector(filterHistory:)];
    segBar.selectedSegment = self.historyFilter;
    [v addSubview:segBar];
    ARSearchBar *hsb =
        [[ARSearchBar alloc] initWithFrame:NSMakeRect(pad, 84, W - pad * 2 - segW - 10, 34)];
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
- (void)selectHistoryFilterBtn:(NSButton *)sender {
    self.historyFilter = sender.tag;
    [self drawHistory];
}
- (void)filterHistory:(ARSegmentedControl *)sender {
    self.historyFilter = sender.selectedSegment;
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
        NSInteger state = [item[@"status"] isEqual:@"transferred"] ? 0 : [item[@"status"] isEqual:@"approved"] ? 3 : [item[@"completed"] boolValue] ? 2 : 1;
        if (self.historyFilter && state != self.historyFilter) continue;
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
            ARDynamicBox *stage=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(12,11,78,52)];
            stage.cornerRadius=7;
            stage.bgColor=arStageBg();
            stage.borderWidth=.8;
            stage.borderColor=arCardBorder();
            stage.wantsLayer=YES;
            stage.layer.cornerRadius=7;
            stage.layer.masksToBounds=YES;
            [r addSubview:stage];
            NSImageView *iv=[[NSImageView alloc] initWithFrame:NSInsetRect(stage.bounds,2,2)];
            iv.imageScaling=NSImageScaleProportionallyUpOrDown;
            iv.wantsLayer=YES;
            iv.layer.cornerRadius=5;
            iv.layer.masksToBounds=YES;
            [stage addSubview:iv];
            __weak NSImageView *weakIv = iv;
            arLoadThumbAsync(thumbPath, 180, ^(NSImage *img) {
              weakIv.image = img;
            });
            textX = 102;
        } else {
            NSString *agRaw = [(item[@"agent"] ?: @"") lowercaseString];
            NSString *agKey = [agRaw containsString:@"claude"] ? @"claude"
                            : ([agRaw containsString:@"codex"] ? @"codex"
                            : ([agRaw containsString:@"opencode"] ? @"opencode"
                            : ([agRaw containsString:@"t3"] ? @"t3"
                            : ([agRaw containsString:@"gemini"] ? @"gemini"
                            : ([agRaw containsString:@"agy"] ? @"agy"
                            : ([agRaw containsString:@"pi"] ? @"pi" : @"manual"))))));
            agentIconBadge(r, agKey, nil, @"doc.text", NSMakeRect(14, 21, 32, 32));
            textX = 56;
        }

        NSString *title = item[@"preview"];
        if (!title.length)
            title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
        caption(r, title, NSMakeRect(textX, 13, rowW - textX - 196, 20), 13.5, YES);

        NSColor *aaGreen = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0],
                                          [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]);
        NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.706 green:0.325 blue:0.035 alpha:1.0],
                                          [NSColor colorWithRed:0.984 green:0.749 blue:0.141 alpha:1.0]);
        NSString *statusLabel = L(@"已记录", @"Saved");
        NSColor *statusColor = NSColor.secondaryLabelColor;
        if ([item[@"status"] isEqual:@"returned"]) {
            statusLabel=L(@"已打回",@"Returned");
        } else if (state==0) {
            statusLabel=L(@"已转交",@"Moved");
        } else if (state == 3) {
            statusLabel = L(@"已通过", @"Done");
            statusColor = aaGreen;
        } else if (state == 2) {
            statusLabel = L(@"待验收", @"Verify");
            statusColor = aaGreen;
        } else if ([item[@"lease"] isKindOfClass:NSDictionary.class] && [item[@"lease"][@"worker"] length]) {
            statusLabel = L(@"已领取", @"Claimed");
            statusColor = arAccentBlue();
        } else if ([item[@"tracked"] boolValue]) {
            statusLabel = L(@"待领取", @"Open");
            statusColor = aaAmber;
        } else if ([item[@"delivery"] isEqual:@"received"]) {
            statusLabel=L(@"已收到",@"Received");
            statusColor=aaGreen;
        } else if ([item[@"delivery"] isEqual:@"queued"]) {
            statusLabel=L(@"已排队",@"Queued");
            statusColor=arAccentBlue();
        } else if ([item[@"delivery"] isEqual:@"launched"]) {
            statusLabel = L(@"已启动", @"Started");
        } else if ([item[@"delivery"] isEqual:@"sent"]) {
            statusLabel = L(@"已发出", @"Sent");
            statusColor = arAccentBlue();
        } else if ([item[@"delivery"] isEqual:@"local"]) {
            statusLabel = L(@"本地", @"Local");
            statusColor = NSColor.secondaryLabelColor;
        } else if ([item[@"delivery"] isEqual:@"blocked"] || [item[@"delivery"] isEqual:@"uncertain"]) {
            statusLabel = [item[@"delivery"] isEqual:@"blocked"] ? L(@"未发出", @"Blocked") : L(@"待确认", @"Check");
            statusColor = aaAmber;
        }
        CGFloat badgeW = arMeasurePillWidth(statusLabel, 58.0);
        pillBadge(r, statusLabel, NSMakeRect(rowW - 138 - badgeW, 27, badgeW, 20), statusColor,
                  [statusColor colorWithAlphaComponent:0.13]);
        ARActionButton *cpBtn =
            actionBtn(r, L(@"复制 MD", @"Copy MD"), NSMakeRect(rowW - 130, 24, 94, 26), self,
                      @selector(copyHistoryRow:), ARBtnSubtle, @"doc.on.doc");
        cpBtn.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
        cpBtn.tag = rawIdx;
        cpBtn.enabled=state!=0;
        cpBtn.identifier = @"copyBtn";
        NSImageView *chev = [NSImageView
            imageViewWithImage:[NSImage imageWithSystemSymbolName:@"chevron.right"
                                         accessibilityDescription:nil]];
        chev.frame = NSMakeRect(rowW - 24, 30, 12, 14);
        chev.contentTintColor = NSColor.secondaryLabelColor;
        [r addSubview:chev];

        NSMutableArray *meta = [NSMutableArray array];
        if ([item[@"agent"] length])
            [meta addObject:item[@"receiver_label"] ?: item[@"agent"]];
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
                     : [NSString stringWithFormat:L(@"在任意窗口按 %@ 点选或框选，再写下修改意见。",
                         @"Press %@ in any window to select an area and add a note."),arCaptureShortcut()],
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
    NSAlert *confirm = arMakeAlert();
    confirm.messageText = L(@"删除这条历史记录？", @"Delete this history record?");
    confirm.informativeText =
        L(@"将同时清理对应的本地截图和录屏缓存，且无法恢复。",
          @"This permanently removes its saved screenshots and recordings.");
    confirm.alertStyle = NSAlertStyleWarning;
    [confirm addButtonWithTitle:L(@"取消", @"Cancel")];
    [confirm addButtonWithTitle:L(@"删除", @"Delete")].hasDestructiveAction = YES;
    if ([confirm runModal] != NSAlertSecondButtonReturn)
        return;
    NSMutableDictionary *command = [@{@"client":@"delete_history",@"id":rid} mutableCopy];
    if (item[@"revision"]) command[@"revision"] = item[@"revision"];
    [self performClientAction:command done:^(NSDictionary *reply){
        if (reply[@"error"]) {
            alert(L(@"删除失败", @"Delete Failed"), reply[@"error"]);
            return;
        }
        self.storageStats = reply;
        // An asynchronous refresh can move the row or open a different review.
        NSMutableArray *updated = [self.historyItems mutableCopy];
        for (NSUInteger i=0;i<updated.count;i++) {
            if (![updated[i][@"id"] isEqual:rid]) continue;
            [updated removeObjectAtIndex:i];
            if (self.selectedHistoryIndex==(NSInteger)i)
                self.selectedHistoryIndex=-1;
            else if (self.selectedHistoryIndex>(NSInteger)i)
                self.selectedHistoryIndex--;
            break;
        }
        self.historyItems = updated;
        if ([self.pendingVerifyInfo[@"id"] isEqual:rid]) {
            self.pendingVerifyInfo = nil;
            [self layoutFloatingDock];
            [self syncFloatingDock];
        }
        if ([reply[@"failed_folders"] integerValue])
            alert(L(@"部分附件未移除",@"Some files remain"),
                L(@"记录已删除。请检查磁盘权限，再到设置中预览并清理剩余附件。",
                  @"The record was removed. Check disk permissions and retry cleanup in Settings."));
        else arHaptic(NSHapticFeedbackPatternGeneric);
        if (self.showingHistory) [self drawHistory];
    }];
}
- (void)handleHistoryActivity:(NSNotification *)notification {
    if (!self.showingHistory || !self.client.visible) return;
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(syncVisibleHistory) object:nil];
    [self performSelector:@selector(syncVisibleHistory) withObject:nil afterDelay:0.2];
}
- (void)syncVisibleHistory {
    if (!self.showingHistory || !self.client.visible || self.binding || NSApp.modalWindow) return;
    NSUInteger load=self.loadID;
    [self performClientAction:@{@"client":@"history", @"limit":@100} done:^(NSDictionary *reply) {
        NSArray *fresh=reply[@"items"];
        if (load!=self.loadID || !self.showingHistory || !self.client.visible || NSApp.modalWindow ||
            ![fresh isKindOfClass:NSArray.class] || [self.historyItems isEqual:fresh]) return;
        NSPoint pos=self.historyScroll.contentView.bounds.origin;
        NSInteger idx=self.selectedHistoryIndex;
        if (idx>=0 && idx<(NSInteger)self.historyItems.count) {
            NSString *rid=self.historyItems[idx][@"id"];
            NSUInteger match=[fresh indexOfObjectPassingTest:^BOOL(NSDictionary *row, NSUInteger n, BOOL *stop) {
                return [row[@"id"] isEqual:rid];
            }];
            if (match==NSNotFound) return;
            self.selectedHistoryIndex=(NSInteger)match;
            self.historyItems=fresh;
            [self drawHistory];
        } else {
            self.historyItems=fresh;
            [self drawHistoryListRows]; // Retain focus and marked text in the search field.
        }
        [self.historyScroll.documentView scrollPoint:pos];
    }];
}
- (void)refreshHistoryWork:(id)sender {
    if (self.selectedHistoryIndex < 0 || self.selectedHistoryIndex >= (NSInteger)self.historyItems.count) return;
    NSString *rid = self.historyItems[self.selectedHistoryIndex][@"id"];
    [self clientRequest:@{@"client":@"history",@"limit":@100} done:^(NSDictionary *reply){
        if (!self.showingHistory || self.selectedHistoryIndex < 0 ||
            self.selectedHistoryIndex >= (NSInteger)self.historyItems.count ||
            ![self.historyItems[self.selectedHistoryIndex][@"id"] isEqual:rid]) return;
        if (reply[@"error"]) { alert(@"AgentReview",reply[@"error"]); return; }
        self.historyItems = reply[@"items"] ?: @[];
        self.selectedHistoryIndex = -1;
        for (NSInteger n=0; n<(NSInteger)self.historyItems.count; n++) {
            if ([self.historyItems[n][@"id"] isEqual:rid]) { self.selectedHistoryIndex=n; break; }
        }
        [self drawHistory];
    }];
}
- (void)releaseHistoryWork:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count) return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSAlert *prompt = arMakeAlert();
    prompt.messageText = L(@"收回这批反馈？",@"Recall this batch?");
    prompt.informativeText = L(@"旧处理者将无法再提交结果。已开始的文件编辑仍可能继续，请先确认对方已经停止。",
                               @"The previous worker can no longer submit. Confirm they stopped editing any files first.");
    [prompt addButtonWithTitle:L(@"取消",@"Cancel")];
    [prompt addButtonWithTitle:L(@"收回",@"Recall")];
    if ([prompt runModal] != NSAlertSecondButtonReturn) return;
    [self performClientAction:@{@"client":@"release_work",@"id":item[@"id"],@"batch":item[@"batch"],@"claim_id":item[@"lease"][@"claim_id"] ?: @""}
        done:^(NSDictionary *reply){
            if (reply[@"error"]) alert(@"AgentReview",reply[@"error"]);
            [self refreshHistoryWork:nil];
        }];
}
- (void)retryOriginal:(NSButton *)sender {
    if (self.sending || getenv("AR_MANUAL_ONLY") || sender.tag<0 || sender.tag>=(NSInteger)self.historyItems.count) return;
    NSDictionary *item=self.historyItems[sender.tag];
    BOOL uncertain=[item[@"delivery"] isEqual:@"uncertain"];
    if (!uncertain && ![item[@"delivery"] isEqual:@"blocked"]) return;
    NSAlert *prompt=arMakeAlert();
    prompt.messageText=[NSString stringWithFormat:L(@"重试发送到 %@？",@"Retry delivery to %@?"),
        item[@"receiver_label"] ?: item[@"agent"] ?: @""];
    prompt.informativeText=uncertain ?
        L(@"先确认原对话没有收到。这次会沿用原批次，重复发送仍可能让助手做两次。",
          @"Check the original chat first. This keeps the batch ID, but the assistant could still act twice.") :
        L(@"只会重试原对话，不会改发到其他会话。",@"Only the original conversation will receive this retry.");
    [prompt addButtonWithTitle:L(@"取消",@"Cancel")];
    [prompt addButtonWithTitle:uncertain ? L(@"确认没收到，重试",@"Missing, Retry") : L(@"重试",@"Retry")];
    if ([prompt runModal]!=NSAlertSecondButtonReturn || self.sending) return;
    [self sendHistoryAction:@{@"client":@"retry_delivery",@"id":item[@"id"],@"batch":item[@"batch"],
        @"revision":item[@"revision"] ?: @"",@"confirmed":@(uncertain)} sender:sender same:YES];
}
- (void)resendHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *rid = item[@"id"] ?: @"";
    if (!rid.length || !self.target.length)
        return;
    NSString *target=self.target;
    if (!target.length || self.sending || [item[@"status"] isEqual:@"transferred"]) return;
    BOOL same=[item[@"receiver_hash"] isEqual:arImageDigest([target dataUsingEncoding:NSUTF8StringEncoding])];
    NSAlert *confirm = arMakeAlert();
    confirm.messageText=[NSString stringWithFormat:same ? L(@"重新发给 %@？",@"Resend to %@?") :
        L(@"转交给 %@？",@"Transfer to %@?"),self.label ?: @""];
    NSString *scope=[item[@"remaining"] integerValue]>0 ?
        L(@"只发未完成的意见和附件。",@"Only pending notes and attachments will be sent.") :
        L(@"已完成的意见会重新打开。",@"Finished notes will be reopened.");
    NSString *handling=same ?
        L(@"会保留讨论记录。请先确认原会话是否已收到。",@"Discussion stays attached. Check whether it already arrived.") :
        L(@"新会话会得到独立副本，不含原讨论、窗口文字、OCR 和源码候选。原批次将停止接收进度。",
          @"A separate copy omits prior discussion, window text, OCR and source hints. The previous batch will stop receiving updates.");
    NSString *files=[item[@"kind"] isEqual:@"document"] ?
        L(@"\n\n修订文档需要附上当前完整文件，包括未标注的页面。",
          @"\n\nRevision includes the entire current file, including unmarked pages.") :
        L(@"\n\n请检查截图和录屏本身是否含有隐私信息。",@"\n\nCheck the images and recordings for private content.");
    confirm.informativeText=[NSString stringWithFormat:@"%@ %@%@",scope,handling,files];
    [confirm addButtonWithTitle:L(@"取消",@"Cancel")];
    [confirm addButtonWithTitle:same ? L(@"重发",@"Resend") : L(@"转交",@"Transfer")];
    if ([confirm runModal]!=NSAlertSecondButtonReturn || ![target isEqual:self.target] || self.sending) return;
    [self sendHistoryAction:@{@"client":@"resend_history",@"id":rid,@"target":target,@"revision":item[@"revision"] ?: @""}
        sender:sender same:same];
}
- (void)sendHistoryAction:(NSDictionary *)command sender:(NSButton *)sender same:(BOOL)same {
    self.sending=YES;
    sender.enabled=NO;
    NSString *title=sender.title;
    sender.title=L(@"发送中…",@"Sending…");
    [self updateBadgeTitle];
    [self performClientAction:command
        done:^(NSDictionary *reply) {
            self.sending=NO;
            [self updateBadgeTitle];
            sender.enabled=YES;
            sender.title=title;
            if (self.showingHistory) [self refreshHistoryWork:nil];
            if (reply[@"error"]) {
                alert(L(@"没有重发",@"Could not resend"),reply[@"error"]);
            } else if (![reply[@"ok"] boolValue]) {
                alert(L(@"投递未确认",@"Check delivery"),reply[@"delivery_error"] ?:
                    L(@"请在最近发送中查看结果。",@"See History for the result."));
            } else if ([reply[@"delivery"] isEqual:@"received"]) {
                [self flashDockToast:L(@"✓ 已确认收到批注",@"✓ Feedback received")];
            } else if ([reply[@"delivery"] isEqual:@"queued"]) {
                [self flashDockToast:L(@"已排队 · 等待处理",@"Queued · Awaiting processing")];
            } else if ([reply[@"delivery"] isEqual:@"launched"]) {
                [self flashDockToast:L(@"已启动终端，等待接收",@"Terminal opened. Awaiting receipt.")];
            } else {
                arHaptic(NSHapticFeedbackPatternGeneric);
                [self flashDockToast:same ? L(@"✓ 已重发",@"✓ Resent") : L(@"✓ 已转交，请查看新记录",@"✓ Transferred. See the new record.")];
            }
        }];
}
- (void)copyHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    if ([item[@"status"] isEqual:@"transferred"] || [item[@"status"] isEqual:@"returned"]) return;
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
    CGFloat savedY=0;
    if (self.showingSettings) {
        for (NSView *view in self.detail.subviews)
            if ([view.identifier isEqual:@"settingsScroll"])
                savedY=((NSScrollView *)view).contentView.bounds.origin.y;
    }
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
    scroll.identifier=@"settingsScroll";
    NSView *body = scroll.documentView;
    CGFloat bw = W - pad * 2;
    CGFloat y = 6;
    CGFloat ip = 16; // inner card horizontal padding

    // Card 1: Floating Dock
    caption(body, L(@"悬浮条", @"FLOATING DOCK"), NSMakeRect(pad + 4, y, 260, 15), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 20;
    NSUInteger hiddenCnt = arHiddenDockApps().count;
    CGFloat dockH = hiddenCnt > 0 ? 132 : 88;
    ARCardView *dockCard = cardBox(body, NSMakeRect(pad, y, bw, dockH));
    ARSwitch *toggle = [[ARSwitch alloc] initWithFrame:NSMakeRect(bw - ip - 42, 10, 42, 24)];
    toggle.state =
        self.dockEnabled && !self.dockDismissed ? NSControlStateValueOn : NSControlStateValueOff;
    toggle.target = self;
    toggle.action = @selector(toggleDockEnabled:);
    toggle.accessibilityLabel = L(@"自动显示在当前应用上方", @"Auto-show floating dock on active windows");
    [dockCard addSubview:toggle];
    caption(dockCard, L(@"自动显示在当前应用上方", @"Auto-show floating dock on active windows"),
            NSMakeRect(ip, 12, bw - ip * 2 - 54, 19), 13, NO)
        .textColor = NSColor.labelColor;
    hairline(dockCard, ip, 44, bw - ip * 2);
    caption(dockCard,
            L(@"拖动左侧六个点调整位置 · 右键可按应用屏蔽",
              @"Drag the six dots to move · right-click dock to hide per app"),
            NSMakeRect(ip, 57, bw - ip * 2 - 134, 18), 12.0, NO);
    actionBtn(dockCard, L(@"恢复默认位置", @"Reset Position"),
              NSMakeRect(bw - ip - 118, 52, 118, 28), self, @selector(resetPlacement:),
              ARBtnSecondary, @"arrow.counterclockwise");
    if (hiddenCnt > 0) {
        hairline(dockCard, ip, 88, bw - ip * 2);
        caption(dockCard,
                arUseEnglish()
                    ? [NSString stringWithFormat:@"Dock hidden in %@", arPlural((NSInteger)hiddenCnt, @"app", @"apps")]
                    : [NSString stringWithFormat:@"已屏蔽 %lu 个应用的悬浮条", (unsigned long)hiddenCnt],
                NSMakeRect(ip, 101, bw - ip * 2 - 140, 18), 12.0, NO);
        actionBtn(dockCard, L(@"清除屏蔽", @"Clear Hidden"),
                  NSMakeRect(bw - ip - 118, 96, 118, 28), self, @selector(clearHiddenDockApps:),
                  ARBtnSubtle, @"eye");
    }
    y += dockH + 14;

    // Card 2: Permissions & Signing (unified Apple Settings Title + inline status pill + Subtitle)
    caption(body, L(@"系统权限与更新", @"PERMISSIONS & UPDATES"), NSMakeRect(pad + 4, y, 280, 15),
            11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 20;
    self.lastScreenGrant = [self hasScreenPermissionForDock];
    self.lastAXGrant = AXIsProcessTrusted();
    NSColor *aaGreen = arDynamicColor([NSColor colorWithRed:0.082 green:0.502 blue:0.239 alpha:1.0],
                                      [NSColor colorWithRed:0.204 green:0.827 blue:0.600 alpha:1.0]);
    NSColor *aaAmber = arDynamicColor([NSColor colorWithRed:0.706 green:0.325 blue:0.035 alpha:1.0],
                                      [NSColor colorWithRed:0.984 green:0.749 blue:0.141 alpha:1.0]);
    BOOL screenPending=[self.pendingPermission isEqual:@"ScreenCapture"] && !self.lastScreenGrant;
    BOOL axPending=[self.pendingPermission isEqual:@"Accessibility"] && !self.lastAXGrant;
    if (screenPending || axPending) {
        savedY=0;
        ARDynamicBox *help=[[ARDynamicBox alloc] initWithFrame:NSMakeRect(pad,y,bw,102)];
        help.flippedCoords=YES;
        help.cornerRadius=12.0;
        help.bgColor=[NSColor.systemOrangeColor colorWithAlphaComponent:0.085];
        help.borderColor=[NSColor.systemOrangeColor colorWithAlphaComponent:0.30];
        help.borderWidth=1.0;
        help.identifier=@"permissionRecovery";
        [body addSubview:help];
        iconBadge(help, @"exclamationmark.triangle.fill", aaAmber, NSMakeRect(ip, 14, 30, 30));
        caption(help,screenPending ? L(@"屏幕录制还没生效",@"Screen access is still off") :
                L(@"辅助功能还没生效",@"Accessibility is still off"),
                NSMakeRect(ip+40,12,bw-ip*2-44,19),13.5,YES).textColor=aaAmber;
        NSString *guide=L(@"如果开关已打开，先重新检测。重启会保留待发批注。",
                          @"Already enabled? Check again. A restart keeps queued notes.");
        caption(help,guide,NSMakeRect(ip+40,33,bw-ip*2-44,18),12,NO).toolTip=guide;
        actionBtn(help,L(@"重新检测",@"Check Again"),NSMakeRect(ip,60,123,29),self,
                  @selector(recheckPermission:),ARBtnPrimary,@"arrow.clockwise").identifier=@"permissionRecheck";
        actionBtn(help,L(@"保存并重启",@"Save & Restart"),NSMakeRect(ip+132,60,139,29),self,
                  @selector(relaunch:),ARBtnSecondary,@"arrow.triangle.2.circlepath").identifier=@"permissionRestart";
        actionBtn(help,L(@"从剪贴板开始",@"Use Clipboard"),NSMakeRect(ip+280,60,143,29),self,
                  @selector(pasteShot:),ARBtnGhost,@"doc.on.clipboard").identifier=@"permissionClipboard";
        y+=114;
    }
    ARCardView *permCard = cardBox(body, NSMakeRect(pad, y, bw, 156));
    for (int i = 0; i < 2; i++) {
        CGFloat ry = i * 52;
        BOOL ok = i ? self.lastAXGrant : self.lastScreenGrant;
        NSString *rTitle = i ? L(@"辅助功能", @"Accessibility") : L(@"屏幕录制", @"Screen Recording");
        NSString *rSub = i ? L(@"可选，用于吸附元素和滚屏", @"Optional for snapping and scrolling")
                           : L(@"仅截屏和录屏需要，剪贴板可直接用", @"Only for screenshots and recordings");
        caption(permCard, rTitle, NSMakeRect(ip, ry + 8, 140, 18), 13, YES).textColor = NSColor.labelColor;
        if (!ok) {
            CGFloat tW = ceil([rTitle sizeWithAttributes:@{NSFontAttributeName : [NSFont systemFontOfSize:13 weight:NSFontWeightSemibold]}].width);
            pillBadge(permCard, L(@"未授权", @"Off"), NSMakeRect(ip + tW + 8, ry + 8, 48, 18),
                      aaAmber, [aaAmber colorWithAlphaComponent:0.14]);
        }
        caption(permCard, rSub, NSMakeRect(ip, ry + 27, bw - ip * 2 - 216, 16), 11.5, NO);
        if (ok) {
            pillBadge(permCard, L(@"● 已授权", @"● Granted"), NSMakeRect(bw - ip - 74, ry + 16, 74, 20),
                      aaGreen, [aaGreen colorWithAlphaComponent:0.13]);
        } else {
            ARActionButton *repair = actionBtn(permCard, L(@"修复", @"Fix"),
                NSMakeRect(bw - ip - 208, ry + 12, 66, 28), self,
                @selector(repairPermission:), ARBtnGhost, @"arrow.clockwise");
            repair.tag = i;
            repair.toolTip = L(@"系统开关已打开却未生效？", @"Already enabled but still unavailable?");
            actionBtn(permCard, L(@"打开系统设置", @"Open Settings"),
                      NSMakeRect(bw - ip - 136, ry + 12, 136, 28), self,
                      i ? @selector(access:) : @selector(openScreenSettings:), ARBtnSecondary,
                      @"arrow.up.forward.square");
        }
        hairline(permCard, ip, ry + 52, bw - ip * 2);
    }
    BOOL standalone=[self isStandalone];
    CGFloat sigW = arUseEnglish() ? 168.0 : 136.0;
    NSString *sigTitle = standalone ? L(@"独立安装版",@"Standalone app") : L(@"更新后保留权限", @"Keep permissions after updates");
    caption(permCard, sigTitle, NSMakeRect(ip, 112, bw-ip*2-(sigW+20), 18), 13, YES)
        .textColor = NSColor.labelColor;
    if (!self.signingStable && !self.signingNeedsRestart) {
        CGFloat stW = ceil([sigTitle sizeWithAttributes:@{NSFontAttributeName : [NSFont systemFontOfSize:13 weight:NSFontWeightSemibold]}].width);
        pillBadge(permCard, L(@"临时签名", @"Ad-hoc"), NSMakeRect(ip + stW + 8, 112, 62, 18),
                  aaAmber, [aaAmber colorWithAlphaComponent:0.14]);
    }
    NSString *signHelp=standalone ?
          L(@"无需本地签名。若更新后授权失效，可在上方修复。",@"No local signing needed. Use Fix if a grant stops working.") :
          L(@"建议在授权前设置，更新应用后保留系统权限",@"Keep macOS permissions across app rebuilds");
    caption(permCard,signHelp,NSMakeRect(ip, 131, bw - ip * 2 - (standalone ? 0 : (sigW + 14)), 16), 11.5, NO)
        .identifier=standalone ? @"standaloneSigning" : @"localSigning";
    if (self.signingNeedsRestart) {
        actionBtn(permCard, L(@"重启生效", @"Restart"), NSMakeRect(bw - ip - 136, 116, 136, 28),
                  self, @selector(relaunch:), ARBtnPrimary, @"arrow.clockwise");
    } else if (self.signingStable) {
        pillBadge(permCard, L(@"● 持久化签名", @"● Persistent"), NSMakeRect(bw - ip - 94, 120, 94, 20),
                  aaGreen, [aaGreen colorWithAlphaComponent:0.13]);
    } else if (!standalone) {
        ARActionButton *sigBtn =
            actionBtn(permCard,
                      self.settingUpSigning ? L(@"配置中…", @"Setting Up…")
                                            : L(@"保留系统授权", @"Keep System Access"),
                      NSMakeRect(bw - ip - sigW, 116, sigW, 28), self, @selector(setupSigningNow:),
                      ARBtnPrimary, @"checkmark.seal.fill");
        sigBtn.enabled = !self.settingUpSigning;
        sigBtn.identifier=@"setupSigning";
    }
    y += 156 + 14;

    // Card 3: Global Shortcuts (clean stacked Apple Settings rows)
    caption(body, L(@"快捷键（点击右侧按键可自定义）", @"GLOBAL SHORTCUTS (CLICK KEYCAP TO RECORD)"),
            NSMakeRect(pad + 4, y, 360, 15), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    actionBtn(body, L(@"恢复默认", @"Reset"), NSMakeRect(pad + bw - 84, y - 4, 84, 22), self,
              @selector(resetHotkeys:), ARBtnGhost, @"arrow.counterclockwise");
    y += 20;
    ARCardView *hkCard = cardBox(body, NSMakeRect(pad, y, bw, 122));
    uint32_t codeA = kVK_ANSI_A, modsA = optionKey | shiftKey;
    uint32_t codeR = kVK_ANSI_R, modsR = optionKey | shiftKey;
    arLoadHotkey(ARHotkeyAnnotateKey, kVK_ANSI_A, optionKey | shiftKey, &codeA, &modsA);
    arLoadHotkey(ARHotkeyRecordKey, kVK_ANSI_R, optionKey | shiftKey, &codeR, &modsR);

    __weak Desk *weakSelf = self;
    caption(hkCard, L(@"点选 / 框选批注", @"Annotate Region"), NSMakeRect(ip, 12, bw - ip * 2 - 120, 19), 13, NO)
        .textColor = NSColor.labelColor;
    ARHotkeyRecorderButton *recA =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(bw - ip - 96, 8, 96, 27)];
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
    hairline(hkCard, ip, 44, bw - ip * 2);

    caption(hkCard, L(@"选区录屏", @"Record Region"), NSMakeRect(ip, 56, bw - ip * 2 - 120, 19), 13, NO)
        .textColor = NSColor.labelColor;
    ARHotkeyRecorderButton *recR =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(bw - ip - 96, 52, 96, 27)];
    recR.currentKeyCode = codeR;
    recR.currentMods = modsR;
    [recR refreshTitle];
    recR.onRecord = ^(uint32_t kc, uint32_t m) {
      arSaveHotkey(ARHotkeyRecordKey, kc, m);
      [weakSelf registerGlobalHotkeys];
      [weakSelf refreshPermissionMenu];
    };
    [hkCard addSubview:recR];
    hairline(hkCard, ip, 88, bw - ip * 2);
    caption(hkCard,
            L(@"悬停单击选元素 · Tab 换层 · 拖拽框选 · 滚动翻页 · F 冻结 · Esc 退出",
              @"Click element · Tab layers · Drag region · Scroll · F freeze · Esc exit"),
            NSMakeRect(ip, 97, bw - ip * 2, 16), 11.5, NO);
    y += 122 + 16;

    // Card 4: Language & Startup
    caption(body, L(@"语言与启动", @"LANGUAGE & STARTUP"), NSMakeRect(pad + 4, y, 260, 16), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    BOOL hasLoginRow = NO;
    if (@available(macOS 13.0, *))
        hasLoginRow = YES;
    CGFloat langH = hasLoginRow ? 98 : 50;
    ARCardView *langCard = cardBox(body, NSMakeRect(pad, y, bw, langH));
    caption(langCard, L(@"界面语言 / Language", @"Interface Language"),
            NSMakeRect(ip, 15, 220, 19), 13, NO)
        .textColor = NSColor.labelColor;
    NSString *langPref = [NSUserDefaults.standardUserDefaults stringForKey:ARLanguageKey] ?: @"auto";
    ARSegmentedControl *langSeg = [ARSegmentedControl
        segmentedWithLabels:@[ L(@"跟随系统", @"Auto"), @"中文", @"English" ]
                      frame:NSMakeRect(bw - ip - 210, 11, 210, 28)
                     target:self
                     action:@selector(languageChanged:)];
    langSeg.selectedSegment =
        [langPref isEqualToString:@"zh"] ? 1 : ([langPref isEqualToString:@"en"] ? 2 : 0);
    [langCard addSubview:langSeg];
    if (@available(macOS 13.0, *)) {
        hairline(langCard, ip, 49, bw - ip * 2);
        BOOL isAppBundle = [NSBundle.mainBundle.bundlePath hasSuffix:@".app"];
        NSTextField *loginTitle = caption(langCard, L(@"登录 macOS 时自动启动 AgentReview", @"Launch AgentReview at login"),
                NSMakeRect(ip, isAppBundle ? 64 : 56, bw - ip * 2 - 64, 19), 13, NO);
        loginTitle.textColor = isAppBundle ? NSColor.labelColor : NSColor.secondaryLabelColor;
        if (!isAppBundle) {
            NSTextField *bundleHint = caption(langCard,
                L(@"仅从 /Applications/AgentReview.app 运行时可用", @"Available when launched from /Applications/AgentReview.app"),
                NSMakeRect(ip, 76, bw - ip * 2 - 64, 15), 11.0, NO);
            bundleHint.textColor = NSColor.tertiaryLabelColor;
        }
        ARSwitch *loginSw = [[ARSwitch alloc] initWithFrame:NSMakeRect(bw - ip - 42, 62, 42, 24)];
        loginSw.enabled = isAppBundle;
        loginSw.accessibilityLabel = L(@"登录 macOS 时自动启动 AgentReview", @"Launch AgentReview at login");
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
        arUseEnglish() ? @[ @"Eco (756px)", @"Balanced", @"Original" ]
                       : @[ @"极致省流", @"标准省流", @"原图无损" ];
    NSString *vMode = self.tokenSavings[@"vision_mode"] ?: @"balanced";
    ARSegmentedControl *vmSeg = [ARSegmentedControl
        segmentedWithLabels:vmLabels
                      frame:NSMakeRect(bw - ip - 264, 11, 264, 28)
                     target:self
                     action:@selector(visionModeChanged:)];
    vmSeg.selectedSegment =
        [vMode isEqual:@"eco"] ? 0 : ([vMode isEqual:@"original"] ? 2 : 1);
    [tokCard addSubview:vmSeg];
    hairline(tokCard, ip, 49, bw - ip * 2);
    NSString *savedFmt = self.tokenSavings[@"estimated_visual_savings"] ?: @"0";
    caption(tokCard,
            L(@"智能缩图 · 估算视觉 Token · 录屏去重 · 源码反查",
              @"Estimates based on image size · deduplicated frames"),
            NSMakeRect(ip, 64, bw - ip * 2 - 172, 18), 11.5, NO);
    NSString *savedBadgeTxt =
        [NSString stringWithFormat:L(@"预计省 %@ Tokens", @"Est. −%@ tok"), savedFmt];
    pillBadge(tokCard, savedBadgeTxt, NSMakeRect(bw - ip - 160, 62, 160, 22),
              NSColor.systemGreenColor, [NSColor.systemGreenColor colorWithAlphaComponent:0.13]);
    y += 98 + 18;

    // Card 5: Storage & Auto-Cleanup
    caption(body, L(@"存储与自动清理", @"STORAGE & AUTO-CLEANUP"), NSMakeRect(pad + 4, y, 260, 16),
            11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    ARCardView *stoCard = cardBox(body, NSMakeRect(pad, y, bw, 124));
    NSString *usedStr = self.storageStats[@"formatted_size"] ?: @"--";
    NSInteger recCnt = [self.storageStats[@"review_count"] integerValue];
    NSInteger retDays =
        self.storageStats[@"retention_days"] ? [self.storageStats[@"retention_days"] integerValue]
                                             : 30;
    NSString *storageLine = arUseEnglish()
        ? [NSString stringWithFormat:@"Local storage: %@ · %@", usedStr, arPlural(recCnt, @"record", @"records")]
        : [NSString stringWithFormat:@"本地缓存：%@ · %ld 条历史记录", usedStr, (long)recCnt];
    caption(stoCard, storageLine, NSMakeRect(ip, 15, bw - ip * 2 - 234, 19), 13, NO).textColor =
        NSColor.labelColor;
    ARActionButton *clearAllBtn =
        actionBtn(stoCard, L(@"清理全部…", @"Clear All…"), NSMakeRect(bw - ip - 108, 11, 108, 26), self,
                  @selector(clearAllHistoryNow:), ARBtnDanger, @"trash");
    clearAllBtn.enabled = !self.pruningStorage;
    ARActionButton *pruneBtn =
        actionBtn(stoCard,
                  self.pruningStorage ? L(@"清理中…", @"Cleaning…")
                                      : L(@"清理过期…", @"Expired…"),
                  NSMakeRect(bw - ip - 226, 11, 112, 26), self, @selector(pruneExpiredNow:),
                  ARBtnSecondary, @"sparkles");
    pruneBtn.enabled = !self.pruningStorage;
    hairline(stoCard, ip, 49, bw - ip * 2);
    caption(stoCard, L(@"自动清理过时记录", @"Auto-delete expired after"),
            NSMakeRect(ip, 64, 190, 19), 13, NO)
        .textColor = NSColor.labelColor;
    NSArray<NSString *> *retLabels = arUseEnglish()
                                         ? @[ @"7d", @"14d", @"30d", @"90d", @"Never" ]
                                         : @[ @"7 天", @"14 天", @"30 天", @"90 天", @"从不" ];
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
    ARSegmentedControl *retSeg = [ARSegmentedControl
        segmentedWithLabels:retLabels
                      frame:NSMakeRect(bw - ip - 266, 60, 266, 28)
                     target:self
                     action:@selector(retentionChanged:)];
    retSeg.enabled = !self.pruningStorage;
    retSeg.selectedSegment = retIdx;
    [stoCard addSubview:retSeg];
    caption(stoCard,L(@"从最近处理时间起算。待处理、待验收的任务会保留。", @"From the last activity. Pending work and verification are kept."),
            NSMakeRect(ip,92,bw-ip*2,20),11.5,NO);
    y += 124 + 18;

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

    // Card 5.6: Optional Extensions ([docs] PDF/PPTX, [web] HTML/Live Web)
    caption(body, L(@"可选扩展（核心桌面批注零重依赖，按需一键安装）",
                    @"OPTIONAL EXTENSIONS (INSTALL ON DEMAND)"),
            NSMakeRect(pad + 4, y, 440, 16), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    ARCardView *extCard = cardBox(body, NSMakeRect(pad, y, bw, 98));
    NSArray<NSDictionary *> *extDefs = @[
        @{
            @"key" : @"docs",
            @"title" : L(@"文档审阅扩展 [docs]", @"Document Review Extra [docs]"),
            @"sub" : L(@"PDF 渲染与 PPTX / DOCX 结构解析（pypdfium2 + python-pptx）",
                       @"PDF rasterization & PPTX/DOCX parsing (pypdfium2 + python-pptx)"),
        },
        @{
            @"key" : @"web",
            @"title" : L(@"动态网页扩展 [web]", @"Live Web Extra [web]"),
            @"sub" : L(@"静态 HTML 报告与独立 Chrome 网页批注（playwright）",
                       @"Static HTML reports & standalone Chrome web annotations (playwright)"),
        },
    ];
    for (NSUInteger i = 0; i < extDefs.count; i++) {
        NSDictionary *ed = extDefs[i];
        NSString *ek = ed[@"key"];
        BOOL installed = [self.extrasStatus[ek] boolValue];
        BOOL busyThis = [self.installingExtra isEqualToString:ek];
        CGFloat ry = i * 49.0;
        if (i > 0)
            hairline(extCard, ip, ry, bw - ip * 2);
        caption(extCard, ed[@"title"], NSMakeRect(ip, ry + 8, bw - ip * 2 - 126, 17), 12.5, YES)
            .textColor = NSColor.labelColor;
        caption(extCard, ed[@"sub"], NSMakeRect(ip, ry + 26, bw - ip * 2 - 126, 15), 11, NO);
        if (installed) {
            pillBadge(extCard, L(@"已安装", @"Installed"),
                      NSMakeRect(bw - ip - 72, ry + 14, 72, 20), NSColor.systemGreenColor,
                      [NSColor.systemGreenColor colorWithAlphaComponent:0.14]);
        } else {
            ARActionButton *ib = actionBtn(
                extCard,
                busyThis ? L(@"安装中…", @"Installing…") : L(@"一键安装", @"Install"),
                NSMakeRect(bw - ip - 96, ry + 11, 96, 26), self, @selector(installExtraNow:),
                ARBtnTint, @"arrow.down.circle");
            ib.identifier = ek;
            ib.font = [NSFont systemFontOfSize:11.5 weight:NSFontWeightMedium];
            ib.enabled = (self.installingExtra.length == 0);
        }
    }
    y += 98 + 18;

    // Card 6: Version & Updates
    caption(body, L(@"版本与更新", @"VERSION & UPDATES"), NSMakeRect(pad + 4, y, 260, 16), 11, YES)
        .textColor = NSColor.secondaryLabelColor;
    y += 22;
    ARCardView *updCard = cardBox(body, NSMakeRect(pad, y, bw, 88));
    NSString *curVer =
        self.updateInfo[@"current"] ?: self.appVersion
            ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"]
            ?: @"0.10.0";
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
    if (savedY>0) {
        [scroll.contentView scrollToPoint:NSMakePoint(0,MIN(savedY,MAX(0,NSHeight(body.bounds)-NSHeight(scroll.contentView.bounds))))];
        [scroll reflectScrolledClipView:scroll.contentView];
    }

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
    if (screenPending || axPending)
        envInfo=L(@"不方便授权？用示例图在本机练习。",@"Prefer to skip access? Try a local sample.");
    NSTextField *envLbl = caption(footBar, envInfo, NSMakeRect(pad, 22, bw - 134, 20), 12.0, NO);
    envLbl.textColor = NSColor.secondaryLabelColor;
    if (screenPending || axPending)
        actionBtn(footBar,L(@"本地练习",@"Practice"),NSMakeRect(W-pad-116,16,116,30),self,
                  @selector(practiceCapture:),ARBtnSecondary,@"play.fill");
    else
        actionBtn(footBar, L(@"重启应用", @"Relaunch"), NSMakeRect(W - pad - 116, 16, 116, 30), self,
                  @selector(relaunch:), ARBtnSecondary, @"arrow.triangle.2.circlepath");
}
- (void)toggleLaunchAtLogin:(ARSwitch *)sw {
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
            alert(L(@"无法修改开机自启", @"Cannot Update Login Item"),
                  err.localizedDescription ?: L(@"请在系统设置 → 登录项中手动调整。", @"Adjust this in System Settings → Login Items."));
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
                    [NSString stringWithFormat:L(@"发现新版本 v%@…", @"Update Available v%@…"), latest];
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
                @"current" : reply[@"updated_to"] ?: (self.appVersion ?: @"0.10.0"),
                @"latest" : reply[@"updated_to"] ?: (self.appVersion ?: @"0.10.0"),
                @"has_update" : @NO,
            };
            if ([reply[@"relaunch_required"] boolValue]) {
                [self relaunch:nil];
                return;
            }
            alert(L(@"更新完成", @"Update Complete"), L(@"AgentReview 已是最新版本。", @"AgentReview is up to date."));
        } else {
            alert(L(@"自动更新失败", @"Auto-Update Failed"),
                  reply[@"error"] ?: L(@"无法完成自动更新，请点击「发布页」手动下载或终端更新。",
                                       @"Automatic update failed. Download from Releases or update via terminal."));
        }
        [self drawSidebar];
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
- (void)installExtraNow:(NSButton *)sender {
    NSString *key = sender.identifier;
    if (self.installingExtra.length || !key.length)
        return;
    self.installingExtra = key;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"install_extras", @"extra" : key}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.installingExtra = nil;
        if ([reply[@"extras"] isKindOfClass:NSDictionary.class])
            self.extrasStatus = reply[@"extras"];
        if ([reply[@"ok"] boolValue]) {
            arHaptic(NSHapticFeedbackPatternGeneric);
            [self flashDockToast:[NSString
                                     stringWithFormat:L(@"✓ [%@] 扩展已安装", @"✓ [%@] Installed"),
                                                      key]];
        } else {
            alert(L(@"安装可选扩展失败", @"Extension Install Failed"),
                  reply[@"error"] ?: L(@"请在终端运行 agentreview install-extras 重试。",
                                       @"Please retry with `agentreview install-extras` in terminal."));
        }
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
- (void)languageChanged:(ARSegmentedControl *)seg {
    NSString *val = seg.selectedSegment == 1 ? @"zh" : (seg.selectedSegment == 2 ? @"en" : @"auto");
    [NSUserDefaults.standardUserDefaults setObject:val forKey:ARLanguageKey];
    [self setupEditMenu];
    [self registerGlobalHotkeys];
    [self refreshPermissionMenu];
    [self layoutFloatingDock];
    [self drawSidebar];
    if (self.showingSettings)
        [self general:nil];
}
- (void)setupSigningNow:(id)sender {
    if ([self isStandalone] || self.settingUpSigning || self.signingNeedsRestart)
        return;
    if (![self prepareForRestart]) return;
    if (sender) {
        NSAlert *a = arMakeAlert();
        a.messageText = L(@"让更新后继续保留系统授权？", @"Keep system access after updates?");
        a.informativeText = L(@"AgentReview 会在本机创建或复用一个受保护的证书，然后重启应用。这样更新后通常不必重新授权。若开关已打开却未生效，可点相应权限旁的「修复」。",
                              @"AgentReview creates or reuses a protected certificate on this Mac, then restarts the app. This usually keeps access across updates. If a permission is enabled but unavailable, use Fix beside it.");
        [a addButtonWithTitle:L(@"取消", @"Cancel")].keyEquivalent = @"\e";
        [a addButtonWithTitle:L(@"继续并重启", @"Continue & Restart")];
        if ([a runModal] != NSAlertSecondButtonReturn) return;
    }
    self.settingUpSigning = YES;
    if (self.showingSettings)
        [self general:nil];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
      NSDictionary *reply = [self bridge:@{@"client" : @"setup_signing"}];
      dispatch_async(dispatch_get_main_queue(), ^{
        self.settingUpSigning = NO;
        if ([reply[@"ok"] boolValue]) {
            self.signingNeedsRestart = YES;
            [NSUserDefaults.standardUserDefaults removeObjectForKey:@"ARContinueWithTemporarySignature"];
            [self relaunch:nil];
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
- (void)visionModeChanged:(ARSegmentedControl *)seg {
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
- (void)reviewSingleEntry:(NSButton *)sender {
    if (self.selectedHistoryIndex < 0 || self.selectedHistoryIndex >= (NSInteger)self.historyItems.count) return;
    NSDictionary *item = self.historyItems[self.selectedHistoryIndex];
    for (NSDictionary *entry in item[@"entries"]) {
        if (![entry[@"comment_id"] isEqual:sender.identifier]) continue;
        if ([entry[@"progress"] isEqual:@"question"]) {
            NSAlert *dialog = arMakeAlert();
            dialog.messageText = entry[@"reply"] ?: @"";
            dialog.informativeText = L(@"回复保存在本条反馈中，Agent 下次读取时可见。", @"The agent can read your reply on its next feedback check.");
            NSTextField *answer = [[NSTextField alloc] initWithFrame:NSMakeRect(0,0,320,26)];
            dialog.accessoryView = answer;
            [dialog addButtonWithTitle:L(@"保存回复",@"Save Reply")];
            [dialog addButtonWithTitle:L(@"取消",@"Cancel")];
            if ([dialog runModal] == NSAlertFirstButtonReturn) {
                [self performClientAction:@{@"client":@"answer_question",@"id":item[@"id"],@"comment_id":sender.identifier,@"answer":answer.stringValue,@"expected":[entry[@"thread"] lastObject][@"seq"] ?: @0}
                    done:^(NSDictionary *response) {
                        if (response[@"error"]) alert(@"AgentReview", response[@"error"]);
                        else [self refreshHistoryWork:nil];
                    }];
            }
        } else if ([entry[@"screen_rect"] count] == 4) {
            NSMutableDictionary *anchor=[entry mutableCopy];
            anchor[@"id"]=item[@"id"];
            self.pendingVerifyInfo=anchor;
            [self triggerPendingVerify:nil];
        } else {
            NSAlert *a = arMakeAlert();
            a.messageText = L(@"仅通过这一条？", @"Accept this item only?");
            a.informativeText = entry[@"text"] ?: @"";
            [a addButtonWithTitle:L(@"通过", @"Accept")]; [a addButtonWithTitle:L(@"取消", @"Cancel")];
            if ([a runModal] == NSAlertFirstButtonReturn) {
                self.verifyReport = @{@"id":item[@"id"], @"comment_id":sender.identifier};
                [self acceptVerifyNow:nil];
            }
        }
        return;
    }
}
- (void)verifyHistoryRow:(NSButton *)sender {
    if (sender.tag < 0 || sender.tag >= (NSInteger)self.historyItems.count)
        return;
    NSDictionary *item = self.historyItems[sender.tag];
    NSString *rid = item[@"id"] ?: @"";
    if ([item[@"verify_count"] integerValue]>0) { [self loadBatchReview:rid]; return; }
    NSArray *rect = [item[@"screen_rect"] isKindOfClass:NSArray.class] ? item[@"screen_rect"] : nil;
    if (!rid.length || rect.count != 4)
        return;
    for (NSDictionary *entry in item[@"entries"]) {
        if (![entry[@"comment_id"] isEqual:item[@"comment_id"]]) continue;
        NSMutableDictionary *anchor=[entry mutableCopy];
        anchor[@"id"]=rid;
        self.pendingVerifyInfo=anchor;
        [self triggerPendingVerify:nil];
        break;
    }
}
- (void)finishCleanupPreview {
    self.pruningStorage = NO;
    if (self.showingSettings) [self general:nil];
    else if (self.showingHistory) [self drawHistory];
}
- (void)previewCleanup:(NSDictionary *)command {
    if (self.pruningStorage) return;
    self.pruningStorage=YES;
    if (self.showingSettings) [self general:nil];
    else if (self.showingHistory) [self drawHistory];
    NSMutableDictionary *preview=[command mutableCopy];
    preview[@"dry_run"]=@YES;
    [self performClientAction:preview done:^(NSDictionary *plan){
        if (plan[@"error"] || ![plan[@"snapshot"] length]) {
            [self finishCleanupPreview];
            alert(L(@"无法预览清理",@"Could not preview cleanup"),
                plan[@"error"] ?: L(@"请重启 AgentReview 后重试。",@"Relaunch AgentReview and try again."));
            return;
        }
        BOOL setting=command[@"days"]!=nil;
        NSString *project=command[@"project"];
        NSInteger records=[plan[@"would_delete"] integerValue];
        NSInteger protectedCount=[plan[@"protected"] integerValue];
        NSInteger files=[plan[@"file_count"] integerValue];
        NSInteger orphanCount=[plan[@"orphan_count"] integerValue];
        if (!records && !orphanCount && !setting) {
            [self finishCleanupPreview];
            NSString *note = arUseEnglish()
                ? [NSString stringWithFormat:@"Nothing to clean up. Skipped %@.",
                                             arPlural(protectedCount, @"protected review", @"protected reviews")]
                : [NSString stringWithFormat:@"没有可清理的记录。已跳过 %ld 条受保护的任务。",
                                             (long)protectedCount];
            if (![plan[@"retention_days"] integerValue] && ![command[@"clear_all"] boolValue])
                note=L(@"自动清理已关闭。选择保留天数后，才能按期限清理。",
                       @"Auto-cleanup is off. Choose a retention period to remove expired records.");
            alert(L(@"本地存储",@"Local storage"),note);
            return;
        }
        if (records || orphanCount) {
            NSAlert *dialog=arMakeAlert();
            dialog.alertStyle=NSAlertStyleWarning;
            dialog.messageText=project.length ? L(@"清理此项目的本地记录？",@"Remove this project’s local history?") :
                setting ? [NSString stringWithFormat:L(@"改为保留 %@ 天并清理？",@"Keep %@ days and clean up?"),command[@"days"]] :
                [command[@"clear_all"] boolValue] ? L(@"清理全部可删除的记录？",@"Clear all eligible history?") :
                L(@"清理已过期的记录？",@"Clean up expired records?");
            NSString *impact = arUseEnglish()
                ? [NSString stringWithFormat:@"Permanently remove %@ and %@. %@ will be skipped.",
                                             arPlural(records, @"review", @"reviews"),
                                             arPlural(files, @"local file", @"local files"),
                                             arPlural(protectedCount, @"protected review", @"protected reviews")]
                : [NSString stringWithFormat:@"将永久删除 %ld 条记录和 %ld 个本地附件，跳过 %ld 条受保护的任务。",
                                             (long)records, (long)files, (long)protectedCount];
            NSString *scope=project.length ? [project stringByAppendingString:@"\n\n"] : @"";
            NSString *warning=[command[@"clear_all"] boolValue] ?
                L(@"可能包含未验收的记录。待发队列和已复制到其他应用的内容不受影响。",
                  @"This may include unverified work. Queued notes and copies in other apps are unaffected.") :
                L(@"待处理和待验收的任务会保留。已发送给其他应用的副本不会被撤回。",
                  @"Pending work and verification are kept. Copies sent to other apps cannot be recalled.");
            dialog.informativeText=[NSString stringWithFormat:@"%@%@\n\n%@",scope,impact,warning];
            [dialog addButtonWithTitle:L(@"取消",@"Cancel")];
            [dialog addButtonWithTitle:L(@"永久删除",@"Delete Permanently")].hasDestructiveAction=YES;
            if ([dialog runModal]!=NSAlertSecondButtonReturn) {
                [self finishCleanupPreview];
                return;
            }
        }
        NSMutableDictionary *confirmed=[command mutableCopy];
        confirmed[@"snapshot"]=plan[@"snapshot"];
        if (self.pendingVerifyInfo[@"id"]) confirmed[@"pending_id"]=self.pendingVerifyInfo[@"id"];
        [self performClientAction:confirmed done:^(NSDictionary *result){
            if (result[@"error"]) {
                [self finishCleanupPreview];
                alert(L(@"清理未完成",@"Cleanup did not finish"),result[@"error"]);
                return;
            }
            self.storageStats=result;
            if ([self.pendingVerifyInfo[@"id"] isEqual:result[@"removed_pending"]]) {
                self.pendingVerifyInfo=nil;
                [self layoutFloatingDock];
                [self syncFloatingDock];
            }
            self.pruningStorage=NO;
            if (self.showingSettings) [self general:nil];
            if (self.showingHistory) [self showHistory:nil];
            else self.historyItems=nil;
            if ([result[@"failed_folders"] integerValue])
                alert(L(@"部分附件未移除",@"Some files remain"),
                    L(@"请检查磁盘权限，再到设置中预览并清理剩余附件。",
                      @"Check disk permissions and retry cleanup in Settings."));
            else if (!setting || records || orphanCount) {
                NSInteger delN = [result[@"deleted"] integerValue];
                NSInteger protN = [result[@"protected"] integerValue];
                alert(L(@"清理完成",@"Cleanup complete"),
                      arUseEnglish()
                          ? [NSString stringWithFormat:@"Removed %@, freed %@. Kept %@.",
                                                       arPlural(delN, @"review", @"reviews"),
                                                       result[@"freed_formatted"],
                                                       arPlural(protN, @"protected review", @"protected reviews")]
                          : [NSString stringWithFormat:@"已删除 %@ 条记录，释放 %@。保留 %@ 条受保护的任务。",
                                                       result[@"deleted"], result[@"freed_formatted"],
                                                       result[@"protected"]]);
            }
        }];
    }];
}
- (void)retentionChanged:(ARSegmentedControl *)seg {
    static const NSInteger days[] = {7,14,30,90,0};
    NSInteger idx = seg.selectedSegment;
    if (idx>=0 && idx<5)
        [self previewCleanup:@{@"client":@"set_retention",@"days":@(days[idx])}];
}
- (void)pruneExpiredNow:(id)sender {
    [self previewCleanup:@{@"client":@"prune_history",@"clear_all":@NO}];
}
- (void)clearAllHistoryNow:(id)sender {
    [self previewCleanup:@{@"client":@"prune_history",@"clear_all":@YES}];
}
- (void)clearHistoryProject:(NSButton *)sender {
    if (sender.identifier.length) [self previewCleanup:@{@"client":@"prune_history",@"clear_all":@YES,@"project":sender.identifier}];
}
