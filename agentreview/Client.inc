// Included in Desk. Only the Python bridge reads agent session metadata.
- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    [self showClient:nil];
    return NO;
}
- (void)showClient:(id)sender {
    if (self.busy || self.recSession)
        return;
    if (!self.client) {
        self.client = [[ARClientWindow alloc]
            initWithContentRect:NSMakeRect(0, 0, 848, 560)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                        backing:NSBackingStoreBuffered
                          defer:NO];
        self.client.title = @"AgentReview";
        self.client.minSize = NSMakeSize(760, 520);
        self.client.releasedWhenClosed = NO;
        self.client.delegate = self;
        [self.client center];
        [self.client setFrameAutosaveName:@"AgentReviewClient"];
        ARStack *root = [[ARStack alloc] initWithFrame:NSMakeRect(0, 0, 848, 560)];
        root.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        self.client.contentView = root;
        self.sidebar = [[ARSidebar alloc] initWithFrame:NSMakeRect(0, 0, 210, 560)];
        self.sidebar.autoresizingMask = NSViewHeightSizable;
        [root addSubview:self.sidebar];
        self.detail = [[ARSheet alloc] initWithFrame:NSMakeRect(210, 0, 638, 560)];
        self.detail.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        [root addSubview:self.detail];
        NSBox *div = rule(root, 209, 0, 1, 560);
        div.autoresizingMask = NSViewHeightSizable;
    }
    [NSApp activateIgnoringOtherApps:YES];
    if (self.client.isMiniaturized)
        [self.client deminiaturize:nil];
    [self.client makeKeyAndOrderFront:nil];
    [self syncFloatingDock];
    [self refreshCatalog:nil];
}
- (void)windowDidBecomeKey:(NSNotification *)note {
    if (note.object == self.client && self.showingSettings)
        [self general:nil];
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
    if (note.object == self.client)
        self.loadID++;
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
    self.showingSettings = NO;
    self.showingHistory = NO;
    self.agentRows = @[];
    self.selectedAgent = nil;
    [self drawSidebar];
    self.detail.subviews = @[];
    self.notice = caption(self.detail, @"正在检测本机 Agent…", NSMakeRect(28, 36, 540, 22), 14, NO);
    [self clientRequest:@{@"client" : @"catalog", @"target" : self.target ?: @""}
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
    CGFloat sh = side.bounds.size.height;
    side.subviews = @[];
    NSTextField *small =
        caption(side, L(@"接收批注", @"RECEIVERS"), NSMakeRect(18, 18, 120, 17), 11.5, YES);
    small.textColor = NSColor.secondaryLabelColor;
    NSButton *refresh =
        control(side, @"", NSMakeRect(164, 12, 28, 28), self, @selector(refreshCatalog:));
    refresh.image = [NSImage imageWithSystemSymbolName:@"arrow.clockwise"
                              accessibilityDescription:@"刷新"];
    refresh.bordered = NO;
    refresh.toolTip = @"重新检测 Agent 和在线对话";

    CGFloat bottomReserved = 104;
    CGFloat listH = MAX(120, sh - 46 - bottomReserved);
    NSScrollView *list = scroller(side, NSMakeRect(10, 44, 190, listH));
    list.documentView.frame = NSMakeRect(0, 0, 190, MAX(listH, 40 * self.agentRows.count));
    NSInteger n = 0;
    NSDictionary *symbols = @{
        @"t3" : @"bubble.left.and.bubble.right",
        @"claude" : @"sun.max",
        @"codex" : @"terminal",
        @"pi" : @"command",
        @"agy" : @"paperplane",
        @"manual" : @"doc.on.doc",
        @"gemini" : @"sparkles"
    };
    for (NSDictionary *item in self.agentRows) {
        NSString *key = item[@"id"];
        BOOL selected =
            !self.showingSettings && !self.showingHistory && [key isEqual:self.selectedAgent[@"id"]];
        ARRow *row = choiceRow(list.documentView, NSMakeRect(0, n * 40, 188, 37), self,
                               @selector(selectAgent:), n, selected, item[@"name"]);
        NSImageView *icon = [NSImageView
            imageViewWithImage:[NSImage imageWithSystemSymbolName:symbols[key]
                                                                      ?: @"dot.radiowaves.left.and.right"
                                         accessibilityDescription:nil]];
        icon.frame = NSMakeRect(10, 9, 18, 18);
        icon.contentTintColor = selected ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
        [row addSubview:icon];
        NSTextField *name = caption(row, item[@"name"], NSMakeRect(36, 9, 126, 19), 13, selected);
        name.textColor = NSColor.labelColor;
        if ([key isEqual:self.activeAgent]) {
            NSView *dot = [[NSView alloc] initWithFrame:NSMakeRect(168, 15, 7, 7)];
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
    rule(side, 16, footerTop, 178, 1);

    ARRow *hist = choiceRow(side, NSMakeRect(10, footerTop + 10, 188, 37), self,
                            @selector(showHistory:), 0, self.showingHistory,
                            L(@"最近发送", @"History"));
    NSImageView *clock = [NSImageView
        imageViewWithImage:[NSImage imageWithSystemSymbolName:@"clock.arrow.circlepath"
                                     accessibilityDescription:nil]];
    clock.frame = NSMakeRect(10, 9, 18, 18);
    clock.contentTintColor =
        self.showingHistory ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
    [hist addSubview:clock];
    NSTextField *histLbl = caption(hist, L(@"最近发送", @"History"), NSMakeRect(36, 9, 130, 19), 13,
                                   self.showingHistory);
    histLbl.textColor = NSColor.labelColor;

    ARRow *general = choiceRow(side, NSMakeRect(10, footerTop + 52, 188, 37), self,
                               @selector(general:), 0, self.showingSettings,
                               L(@"通用设置", @"Settings"));
    NSImageView *gear = [NSImageView
        imageViewWithImage:[NSImage imageWithSystemSymbolName:@"gearshape"
                                     accessibilityDescription:nil]];
    gear.frame = NSMakeRect(10, 9, 18, 18);
    gear.contentTintColor =
        self.showingSettings ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
    [general addSubview:gear];
    NSTextField *genLbl = caption(general, L(@"通用设置", @"Settings"), NSMakeRect(36, 9, 92, 19),
                                  13, self.showingSettings);
    genLbl.textColor = NSColor.labelColor;
    if ([self.updateInfo[@"has_update"] boolValue]) {
        pillBadge(general, L(@"新版本", @"New"), NSMakeRect(132, 9, 46, 19),
                  NSColor.controlAccentColor,
                  [NSColor.controlAccentColor colorWithAlphaComponent:0.16]);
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
    self.search = nil;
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
    caption(v, agent[@"name"], NSMakeRect(pad, 20, W - pad * 2 - 280, 30), 22, YES);
    caption(v,
            [NSString stringWithFormat:L(@"当前接收者 · %@", @"Active receiver · %@"),
                                       self.label ?: L(@"未连接", @"Not linked")],
            NSMakeRect(pad, 54, W - pad * 2, 19), 12.5, NO);

    CGFloat footY = H - 64;
    rule(v, 0, footY, W, 1);
    self.notice = caption(v, @"", NSMakeRect(pad, footY + 21, W - pad * 2 - 140, 20), 12.5, NO);
    self.connect = control(v, L(@"设为接收者", @"Set Receiver"),
                           NSMakeRect(W - pad - 126, footY + 16, 126, 30), self,
                           @selector(bindClient:));
    self.connect.keyEquivalent = @"\r";
    self.connect.enabled = NO;

    if (getenv("AR_MANUAL_ONLY")) {
        self.notice.stringValue = L(@"本次以仅复制模式启动", @"Running in copy-only mode");
        return;
    }
    if (manual || online) {
        caption(v,
                manual ? L(@"复制到剪贴板（结构化 Markdown）",
                           @"Copy to Clipboard (Structured Markdown)")
                       : L(@"在原对话中接收一批批注", @"Receive One Batch in Live Chat"),
                NSMakeRect(pad, 132, W - pad * 2, 24), 16, YES);
        caption(v,
                manual ? L(@"发送时复制含截图路径、元素路径与 OCR 的 Markdown，直接粘贴到任意 AI 即可。",
                           @"Copies self-contained Markdown with crop paths, element breadcrumbs & OCR.")
                       : L(@"此连接仅在对方等待期间有效，超时后请在原对话重新执行 listen。",
                           @"Active only while the chat listener is waiting. Run listen again after timeout."),
                NSMakeRect(pad, 166, W - pad * 2, 22), 13, NO);
        if ([agent[@"mode"] length])
            caption(v, agent[@"mode"], NSMakeRect(pad, 198, W - pad * 2, 20), 12.5, NO);
        self.connect.enabled = YES;
        return;
    }
    CGFloat rightX = W - pad;
    if (![key isEqual:@"t3"]) {
        rightX -= 92;
        control(v, L(@"新对话…", @"New Chat…"), NSMakeRect(rightX, 22, 92, 28), self,
                @selector(newClientSession:));
    }
    if ([key isEqual:@"gemini"]) {
        rightX -= 104;
        control(v, L(@"指定会话…", @"Session ID…"), NSMakeRect(rightX, 22, 96, 28), self,
                @selector(geminiSession:));
    }
    if ([@[ @"claude", @"codex", @"cursor", @"gemini" ] containsObject:key]) {
        BOOL connected = [self.integrations[key] boolValue];
        NSString *btnTxt = self.integratingAgent
                               ? L(@"处理中…", @"Working…")
                               : (connected ? L(@"断开 MCP", @"Disconnect MCP")
                                            : L(@"一键接入 MCP", @"Connect MCP"));
        CGFloat mw = arUseEnglish() ? 116 : 104;
        rightX -= (mw + 8);
        NSButton *mcpBtn = control(v, btnTxt, NSMakeRect(rightX, 22, mw, 28), self,
                                   @selector(toggleAgentIntegration:));
        mcpBtn.enabled = !self.integratingAgent;
        if (!connected)
            mcpBtn.bezelColor = NSColor.controlAccentColor;
        CGFloat bw2 = arUseEnglish() ? 78 : 74;
        rightX -= (bw2 + 8);
        pillBadge(v, connected ? L(@"MCP 已接入", @"MCP Ready") : L(@"未接入 MCP", @"No MCP"),
                  NSMakeRect(rightX, 26, bw2, 20),
                  connected ? NSColor.systemGreenColor : NSColor.secondaryLabelColor,
                  connected ? [NSColor.systemGreenColor colorWithAlphaComponent:0.15]
                            : [NSColor.quaternaryLabelColor colorWithAlphaComponent:0.20]);
    }

    CGFloat folderW = 136;
    self.search =
        [[NSSearchField alloc] initWithFrame:NSMakeRect(pad, 88, W - pad * 2 - folderW - 10, 26)];
    self.search.placeholderString = @"搜索对话、项目、分支或编号";
    self.search.stringValue = searchText ?: @"";
    self.search.delegate = self;
    [v addSubview:self.search];
    self.folderButton = control(
        v,
        self.folder ? [@"清除 · " stringByAppendingString:self.folder.lastPathComponent]
                    : @"选择项目…",
        NSMakeRect(W - pad - folderW, 87, folderW, 28), self, @selector(filterFolder:));
    self.folderButton.toolTip = self.folder ?: @"按项目筛选";

    CGFloat listTop = 128;
    CGFloat listH = MAX(140, footY - listTop - 12);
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
    self.sessions = @[];
    self.connect.enabled = NO;
    self.conversations.documentView.subviews = @[];
    self.notice.stringValue = @"正在读取最近对话…";
    self.folderButton.title =
        self.folder ? [@"清除 · " stringByAppendingString:self.folder.lastPathComponent] : @"选择项目…";
    self.folderButton.toolTip = self.folder ?: @"按项目筛选";
    self.notice.textColor = NSColor.secondaryLabelColor;
    [self clientRequest:@{
        @"client" : @"sessions",
        @"agent" : self.selectedAgent[@"id"],
        @"folder" : self.folder ?: @""
    }
                   done:^(NSDictionary *reply) {
                     self.sessions = reply[@"sessions"] ?: @[];
                     [self updateSessionNoticeWithMatchCount:self.sessions.count];
                     [self drawSessions];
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
- (void)controlTextDidChange:(NSNotification *)note {
    if (!self.binding && note.object == self.search) {
        self.chosen = nil;
        self.connect.enabled = NO;
        [self drawSessions];
    }
}
- (void)drawSessions {
    if (!self.conversations)
        return;
    NSView *doc = self.conversations.documentView;
    CGFloat listW = self.conversations.bounds.size.width;
    CGFloat rowW = listW - 4;
    doc.subviews = @[];
    NSString *q = self.search.stringValue ?: @"";
    NSInteger n = 0, idx = 0;
    for (NSDictionary *item in self.sessions) {
        NSInteger tag = idx++;
        BOOL hosted = [item[@"source"] isEqual:@"t3"];
        NSString *route = hosted ? @"t3" : self.selectedAgent[@"id"];
        NSString *provider = item[@"provider"] ?: @"";
        NSString *branch = item[@"branch"] ?: @"";
        NSString *text = [NSString stringWithFormat:@"%@ %@ %@ %@ %@ %@", item[@"title"] ?: @"",
                                                    item[@"project"] ?: @"", item[@"id"] ?: @"",
                                                    route, provider, branch];
        if (q.length && ![text localizedCaseInsensitiveContainsString:q])
            continue;
        BOOL active = [self.activeAgent isEqual:route] && [self.activeSession isEqual:item[@"id"]];
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 62, rowW, 58), self, @selector(selectSession:),
                             tag, [self.chosen isEqual:item], item[@"title"]);
        r.doubleAction = @selector(bindClient:);

        NSString *timeStr = relativeTimeText([item[@"updated_at"] doubleValue]);
        CGFloat rightReserve = active ? 76 : (timeStr.length ? 92 : 14);
        caption(r, item[@"title"] ?: @"未命名", NSMakeRect(12, 8, rowW - rightReserve - 16, 20), 13.5,
                YES);

        if (active) {
            pillBadge(r, @"使用中", NSMakeRect(rowW - 66, 9, 54, 19), NSColor.systemGreenColor,
                      [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
        } else if (timeStr.length) {
            NSTextField *tLbl = caption(r, timeStr, NSMakeRect(rowW - 92, 10, 80, 16), 11.5, NO);
            tLbl.alignment = NSTextAlignmentRight;
        }

        NSString *sid = item[@"id"] ?: @"";
        NSString *shortID = [sid substringFromIndex:sid.length > 8 ? sid.length - 8 : 0];
        NSString *rawProj = item[@"project"] ?: @"";
        NSMutableArray *subParts = [NSMutableArray array];
        if (shortID.length)
            [subParts addObject:shortID];
        if (hosted) {
            NSString *provTag = provider.length ? [NSString stringWithFormat:@"T3 · %@", provider] : @"T3 Code";
            [subParts addObject:provTag];
            if ([item[@"settled"] boolValue])
                [subParts addObject:@"已结束"];
        }
        if (branch.length)
            [subParts addObject:[NSString stringWithFormat:@"[%@]", branch]];
        if ([route isEqual:@"agy"]) {
            [subParts addObject:@"独立 agy · 发送前选目录"];
        } else if (rawProj.length) {
            [subParts addObject:[rawProj stringByAbbreviatingWithTildeInPath]];
        }
        caption(r, [subParts componentsJoinedByString:@" · "], NSMakeRect(12, 32, rowW - 24, 17),
                11.5, NO);
        r.toolTip = text;
        n++;
    }
    doc.frame = NSMakeRect(0, 0, listW, MAX(self.conversations.bounds.size.height, n * 62));
    if (!self.chosen)
        [self updateSessionNoticeWithMatchCount:n];
    if (!n)
        caption(doc, q.length ? @"没有匹配的对话" : @"没有可用对话，请切换项目或选择其他 Agent。",
                NSMakeRect(12, 36, rowW - 24, 24), 13.5, NO);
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
        for (NSMutableDictionary *entry in self.queue)
            entry[@"target"] = self.target;
        [self saveQueueToDisk];
        [self updateLabel];
        self.activeAgent = route;
        self.activeSession = session;
        [self displayAgent:self.selectedAgent];
        self.notice.textColor = NSColor.systemGreenColor;
        self.notice.stringValue = @"已切换 · 现在可以关闭窗口并批注";
      });
    });
}
- (void)showHistory:(id)sender {
    if (self.binding)
        return;
    self.loadID++;
    self.showingSettings = NO;
    self.showingHistory = YES;
    self.selectedHistoryIndex = -1;
    [self drawSidebar];
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width;
    v.subviews = @[];
    caption(v, L(@"最近发送", @"History"), NSMakeRect(28, 20, 300, 30), 22, YES);
    self.notice = caption(v, L(@"正在加载最近批注记录…", @"Loading recent batches…"),
                          NSMakeRect(28, 60, W - 56, 20), 13, NO);
    [self clientRequest:@{@"client" : @"history", @"limit" : @30}
                   done:^(NSDictionary *reply) {
                     self.historyItems = reply[@"items"] ?: @[];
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

    control(v, L(@"← 返回", @"← Back"), NSMakeRect(pad, 20, 76, 28), self,
            @selector(backToHistoryList:));
    NSString *title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
    caption(v, title, NSMakeRect(pad + 86, 20, W - pad * 2 - 200, 28), 19, YES);

    NSButton *cpBtn = control(v, L(@"复制全部 MD", @"Copy All MD"),
                              NSMakeRect(W - pad - 108, 20, 108, 28), self,
                              @selector(copyHistoryRow:));
    cpBtn.tag = idx;
    cpBtn.identifier = @"copyBtn";
    cpBtn.bezelColor = NSColor.controlAccentColor;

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
    NSString *tStr = relativeTimeText([item[@"created"] doubleValue]);
    if (tStr.length)
        [meta addObject:tStr];
    caption(v, [meta componentsJoinedByString:@" · "], NSMakeRect(pad, 54, W - pad * 2, 18), 12.5,
            NO);

    CGFloat listH = MAX(160, H - 96);
    NSScrollView *scroll = scroller(v, NSMakeRect(pad, 82, W - pad * 2, listH));
    NSView *doc = scroll.documentView;
    CGFloat cardW = W - pad * 2 - 6;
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

        NSView *card = [[ARStack alloc] initWithFrame:NSMakeRect(0, y, cardW, cy)];
        card.wantsLayer = YES;
        card.layer.cornerRadius = 10;
        card.layer.borderWidth = 1.0;
        card.layer.borderColor = [NSColor.separatorColor colorWithAlphaComponent:0.45].CGColor;
        card.layer.backgroundColor =
            [NSColor.controlBackgroundColor colorWithAlphaComponent:0.55].CGColor;

        CGFloat innerY = 12;
        NSString *kindBadge =
            isRec
                ? [NSString stringWithFormat:L(@"#%ld 录屏 · %lds", @"#%ld Video · %lds"),
                                             (long)num, (long)MAX(1, (durMs + 500) / 1000)]
                : [NSString stringWithFormat:L(@"#%ld 截图批注", @"#%ld Screenshot"), (long)num];
        ARPillView *kb = pillBadge(
            card, kindBadge, NSMakeRect(12, innerY + 2, isRec ? 116 : 92, 20),
            isRec ? NSColor.systemRedColor : NSColor.controlAccentColor,
            [(isRec ? NSColor.systemRedColor : NSColor.controlAccentColor)
                colorWithAlphaComponent:0.14]);
        CGFloat ctxX = NSMaxX(kb.frame) + 10;
        CGFloat rightBtnX = cardW - 12;

        if (isRec && videoPath.length &&
            [NSFileManager.defaultManager isReadableFileAtPath:videoPath]) {
            NSButton *rev = control(card, L(@"访达", @"Finder"),
                                    NSMakeRect(rightBtnX - 58, innerY - 1, 58, 24), self,
                                    @selector(revealHistoryFile:));
            rev.controlSize = NSControlSizeSmall;
            rev.identifier = videoPath;
            rightBtnX -= 64;
            NSButton *play = control(card, L(@"▶ 播放视频", @"▶ Play Video"),
                                     NSMakeRect(rightBtnX - 94, innerY - 1, 94, 24), self,
                                     @selector(openHistoryFile:));
            play.controlSize = NSControlSizeSmall;
            play.bezelColor = NSColor.controlAccentColor;
            play.identifier = videoPath;
            rightBtnX -= 100;
        } else if (hasCropImg) {
            NSButton *rev = control(card, L(@"访达", @"Finder"),
                                    NSMakeRect(rightBtnX - 58, innerY - 1, 58, 24), self,
                                    @selector(revealHistoryFile:));
            rev.controlSize = NSControlSizeSmall;
            rev.identifier = cropPath;
            rightBtnX -= 64;
            NSButton *openImg = control(card, L(@"查看大图", @"Open Image"),
                                        NSMakeRect(rightBtnX - 86, innerY - 1, 86, 24), self,
                                        @selector(openHistoryFile:));
            openImg.controlSize = NSControlSizeSmall;
            openImg.identifier = cropPath;
            rightBtnX -= 92;
        }
        if (ctx.length && rightBtnX > ctxX + 40) {
            caption(card, ctx, NSMakeRect(ctxX, innerY + 3, rightBtnX - ctxX - 6, 18), 11.5, NO);
        }
        innerY += headerH + 6;

        if (hasCropImg) {
            NSImage *img = [[NSImage alloc] initWithContentsOfFile:cropPath];
            NSButton *imgBtn =
                [[NSButton alloc] initWithFrame:NSMakeRect(12, innerY, cardW - 24, mediaH)];
            imgBtn.bordered = NO;
            imgBtn.title = @"";
            imgBtn.image = img;
            imgBtn.imageScaling = NSImageScaleProportionallyDown;
            imgBtn.target = self;
            imgBtn.action = @selector(openHistoryFile:);
            imgBtn.identifier = cropPath;
            imgBtn.toolTip = L(@"点击用系统预览打开原图", @"Click to open full-size image");
            imgBtn.wantsLayer = YES;
            imgBtn.layer.cornerRadius = 8;
            imgBtn.layer.backgroundColor =
                [NSColor.underPageBackgroundColor colorWithAlphaComponent:0.85].CGColor;
            imgBtn.layer.borderWidth = 0.8;
            imgBtn.layer.borderColor = [NSColor.separatorColor colorWithAlphaComponent:0.4].CGColor;
            imgBtn.layer.masksToBounds = YES;
            [card addSubview:imgBtn];
            innerY += mediaH + 10;
        } else if (hasKfs) {
            CGFloat kx = 12;
            NSUInteger maxKf = MIN(kfs.count, (NSUInteger)4);
            CGFloat kfW = floor((cardW - 24 - (maxKf - 1) * 8) / MAX(1, maxKf));
            for (NSUInteger i = 0; i < maxKf; i++) {
                NSString *kp = kfs[i];
                NSImage *kImg = [[NSImage alloc] initWithContentsOfFile:kp];
                NSButton *kbBtn =
                    [[NSButton alloc] initWithFrame:NSMakeRect(kx, innerY, kfW, mediaH)];
                kbBtn.bordered = NO;
                kbBtn.title = @"";
                kbBtn.image = kImg;
                kbBtn.imageScaling = NSImageScaleProportionallyDown;
                kbBtn.target = self;
                kbBtn.action = @selector(openHistoryFile:);
                kbBtn.identifier = kp;
                kbBtn.toolTip = L(@"点击查看关键帧", @"Click to open keyframe");
                kbBtn.wantsLayer = YES;
                kbBtn.layer.cornerRadius = 6;
                kbBtn.layer.backgroundColor =
                    [NSColor.underPageBackgroundColor colorWithAlphaComponent:0.85].CGColor;
                kbBtn.layer.borderWidth = 0.8;
                kbBtn.layer.borderColor =
                    [NSColor.separatorColor colorWithAlphaComponent:0.4].CGColor;
                kbBtn.layer.masksToBounds = YES;
                [card addSubview:kbBtn];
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
    v.subviews = @[];
    caption(v, L(@"最近发送", @"History"), NSMakeRect(pad, 20, 260, 30), 22, YES);
    caption(v,
            L(@"点击任意记录查看全部截图、录屏与批注详情，或直接复制 Markdown",
              @"Click any batch to view all screenshots, recordings & notes, or copy Markdown"),
            NSMakeRect(pad, 54, W - pad * 2 - 90, 19), 12.5, NO);
    control(v, L(@"刷新", @"Refresh"), NSMakeRect(W - pad - 76, 22, 76, 28), self,
            @selector(showHistory:));

    CGFloat listH = MAX(140, H - 104);
    NSScrollView *list = scroller(v, NSMakeRect(pad, 88, W - pad * 2, listH));
    NSView *doc = list.documentView;
    CGFloat rowW = W - pad * 2 - 4;
    NSInteger n = 0;
    for (NSDictionary *item in self.historyItems) {
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 76, rowW, 70), self,
                             @selector(openHistoryDetail:), n, NO, item[@"name"]);
        NSString *thumbPath = item[@"thumb_path"] ?: @"";
        BOOL hasThumb = thumbPath.length &&
                        [NSFileManager.defaultManager isReadableFileAtPath:thumbPath];
        CGFloat textX = 12;
        if (hasThumb) {
            NSImageView *iv = [[NSImageView alloc] initWithFrame:NSMakeRect(10, 10, 74, 50)];
            iv.image = [[NSImage alloc] initWithContentsOfFile:thumbPath];
            iv.imageScaling = NSImageScaleProportionallyUpOrDown;
            iv.wantsLayer = YES;
            iv.layer.cornerRadius = 6;
            iv.layer.masksToBounds = YES;
            iv.layer.borderWidth = 0.6;
            iv.layer.borderColor = [NSColor.separatorColor colorWithAlphaComponent:0.45].CGColor;
            [r addSubview:iv];
            textX = 94;
        }

        NSString *title = item[@"preview"];
        if (!title.length)
            title = item[@"name"] ?: L(@"桌面批注", @"Desktop Annotation");
        caption(r, title, NSMakeRect(textX, 11, rowW - textX - 186, 20), 13.5, YES);

        NSString *statusLabel = L(@"已记录", @"Saved");
        NSColor *statusColor = NSColor.secondaryLabelColor;
        if ([item[@"completed"] boolValue]) {
            statusLabel = L(@"已完成", @"Done");
            statusColor = NSColor.systemGreenColor;
        } else if ([item[@"delivery"] isEqual:@"sent"] || [item[@"delivery"] isEqual:@"launched"]) {
            statusLabel = L(@"已送达", @"Sent");
            statusColor = NSColor.systemBlueColor;
        } else if ([item[@"delivery"] isEqual:@"local"]) {
            statusLabel = L(@"已复制", @"Copied");
            statusColor = NSColor.secondaryLabelColor;
        } else if ([item[@"delivery"] isEqual:@"blocked"] || [item[@"delivery"] isEqual:@"uncertain"]) {
            statusLabel = L(@"待确认", @"Pending");
            statusColor = NSColor.systemOrangeColor;
        }
        pillBadge(r, statusLabel, NSMakeRect(rowW - 172, 25, 58, 20), statusColor,
                  [statusColor colorWithAlphaComponent:0.14]);
        NSButton *cpBtn = control(r, L(@"复制 MD", @"Copy MD"),
                                  NSMakeRect(rowW - 106, 22, 94, 26), self,
                                  @selector(copyHistoryRow:));
        cpBtn.tag = n;
        cpBtn.identifier = @"copyBtn";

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
                NSMakeRect(textX, 38, rowW - textX - 188, 17), 11.5, NO);
        n++;
    }
    doc.frame = NSMakeRect(0, 0, W - pad * 2, MAX(listH, n * 76));
    if (!n)
        caption(doc,
                L(@"还没有发送过批注，按 ⌥⇧A 开始第一次桌面批注吧。",
                  @"No annotations sent yet. Press ⌥⇧A anywhere to start."),
                NSMakeRect(12, 36, rowW - 24, 24), 13.5, NO);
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
    NSString *prevTitle = targetBtn.title;
    NSString *copiedLbl = L(@"已复制 ✓", @"Copied ✓");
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
    self.showingSettings = YES;
    self.showingHistory = NO;
    [self drawSidebar];
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width, H = v.bounds.size.height, pad = 28;
    v.subviews = @[];
    caption(v, L(@"通用设置", @"General Settings"), NSMakeRect(pad, 20, 420, 30), 22, YES);

    CGFloat footY = H - 64;
    NSScrollView *scroll = scroller(v, NSMakeRect(0, 62, W, MAX(120, footY - 64)));
    NSView *body = scroll.documentView;
    CGFloat bw = W - pad * 2;
    CGFloat y = 8;

    caption(body, L(@"悬浮条", @"Floating Dock"), NSMakeRect(pad, y, 300, 20), 14, YES);
    y += 28;
    NSSwitch *toggle = [[NSSwitch alloc] initWithFrame:NSMakeRect(W - pad - 42, y - 2, 42, 24)];
    toggle.state =
        self.dockEnabled && !self.dockDismissed ? NSControlStateValueOn : NSControlStateValueOff;
    toggle.target = self;
    toggle.action = @selector(toggleDockEnabled:);
    [body addSubview:toggle];
    caption(body, L(@"自动显示在当前应用上方", @"Auto-show floating dock on active windows"),
            NSMakeRect(pad, y, 360, 20), 13.5, NO)
        .textColor = NSColor.labelColor;
    y += 34;
    caption(body,
            L(@"拖动左侧六个点调整位置 · 右键可按应用屏蔽",
              @"Drag the six dots to move · right-click dock to hide per app"),
            NSMakeRect(pad, y + 4, 360, 18), 12.5, NO);
    control(body, L(@"恢复自动定位", @"Reset Position"), NSMakeRect(W - pad - 124, y - 2, 124, 28),
            self, @selector(resetPlacement:));
    y += 38;
    NSUInteger hiddenCnt = arHiddenDockApps().count;
    if (hiddenCnt > 0) {
        caption(body,
                [NSString stringWithFormat:L(@"已屏蔽 %lu 个应用的悬浮条",
                                             @"Dock hidden in %lu app(s)"),
                                           (unsigned long)hiddenCnt],
                NSMakeRect(pad, y + 4, 340, 18), 12.5, NO);
        control(body, L(@"清除应用屏蔽", @"Clear Hidden Apps"),
                NSMakeRect(W - pad - 134, y - 2, 134, 28), self, @selector(clearHiddenDockApps:));
        y += 36;
    }

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, L(@"系统权限与签名", @"Permissions & Signing"), NSMakeRect(pad, y, 330, 20), 14,
            YES);
    y += 28;
    for (int i = 0; i < 2; i++) {
        BOOL ok = i ? AXIsProcessTrusted() : CGPreflightScreenCaptureAccess();
        caption(body,
                i ? L(@"辅助功能 · 识别元素、层级与窗口", @"Accessibility · Element & URL inspection")
                  : L(@"屏幕录制 · 截图、OCR 与选区录屏", @"Screen Recording · Capture, OCR & video"),
                NSMakeRect(pad, y, bw - 196, 20), 13.5, NO)
            .textColor = NSColor.labelColor;
        if (ok) {
            pillBadge(body, L(@"已授权", @"Granted"), NSMakeRect(W - pad - 68, y, 68, 20),
                      NSColor.systemGreenColor,
                      [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
        } else {
            pillBadge(body, L(@"未授权", @"Missing"), NSMakeRect(W - pad - 196, y, 62, 20),
                      NSColor.systemOrangeColor,
                      [NSColor.systemOrangeColor colorWithAlphaComponent:0.15]);
            control(body, L(@"打开系统设置", @"Open Settings"),
                    NSMakeRect(W - pad - 124, y - 4, 124, 28), self,
                    i ? @selector(access:) : @selector(openScreenSettings:));
        }
        y += 36;
    }
    caption(body,
            L(@"本地代码签名 · 更新重编后保留权限",
              @"Code Signing · Keeps TCC permissions across rebuilds"),
            NSMakeRect(pad, y, bw - 220, 20), 13.5, NO)
        .textColor = NSColor.labelColor;
    if (self.signingStable) {
        pillBadge(body, L(@"持久化签名", @"Persistent"), NSMakeRect(W - pad - 82, y, 82, 20),
                  NSColor.systemGreenColor,
                  [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
    } else {
        pillBadge(body, L(@"临时签名", @"Ad-hoc"), NSMakeRect(W - pad - 208, y, 66, 20),
                  NSColor.systemOrangeColor,
                  [NSColor.systemOrangeColor colorWithAlphaComponent:0.15]);
        NSButton *sigBtn = control(body,
                                   self.settingUpSigning ? L(@"配置中…", @"Setting up…")
                                                         : L(@"开启持久化签名", @"Enable Signing"),
                                   NSMakeRect(W - pad - 134, y - 4, 134, 28), self,
                                   @selector(setupSigningNow:));
        sigBtn.enabled = !self.settingUpSigning;
    }
    y += 38;

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, L(@"快捷键（点击按钮可自定义）", @"Global Shortcuts (Click to Record)"),
            NSMakeRect(pad, y, 360, 20), 14, YES);
    control(body, L(@"恢复默认", @"Reset Defaults"), NSMakeRect(W - pad - 102, y - 4, 102, 26), self,
            @selector(resetHotkeys:));
    y += 30;
    uint32_t codeA = kVK_ANSI_A, modsA = optionKey | shiftKey;
    uint32_t codeR = kVK_ANSI_R, modsR = optionKey | shiftKey;
    arLoadHotkey(ARHotkeyAnnotateKey, kVK_ANSI_A, optionKey | shiftKey, &codeA, &modsA);
    arLoadHotkey(ARHotkeyRecordKey, kVK_ANSI_R, optionKey | shiftKey, &codeR, &modsR);

    __weak Desk *weakSelf = self;
    caption(body, L(@"点选 / 框选批注", @"Annotate Screen"), NSMakeRect(pad, y + 3, 120, 20), 13, NO)
        .textColor = NSColor.labelColor;
    ARHotkeyRecorderButton *recA =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(pad + 124, y - 1, 126, 26)];
    recA.bezelStyle = NSBezelStyleRounded;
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
    [body addSubview:recA];

    caption(body, L(@"选区录屏", @"Record Region"), NSMakeRect(pad + 270, y + 3, 96, 20), 13, NO)
        .textColor = NSColor.labelColor;
    ARHotkeyRecorderButton *recR =
        [[ARHotkeyRecorderButton alloc] initWithFrame:NSMakeRect(pad + 368, y - 1, 126, 26)];
    recR.bezelStyle = NSBezelStyleRounded;
    recR.currentKeyCode = codeR;
    recR.currentMods = modsR;
    [recR refreshTitle];
    recR.onRecord = ^(uint32_t kc, uint32_t m) {
      arSaveHotkey(ARHotkeyRecordKey, kc, m);
      [weakSelf registerGlobalHotkeys];
      [weakSelf refreshPermissionMenu];
    };
    [body addSubview:recR];
    y += 34;
    caption(body,
            L(@"框选时按 Tab / ↑ 或滚轮扩大到父容器，按 Space 选整窗，按 C 复制取色，Esc 取消。",
              @"During capture: Tab / ↑ / scroll expands parent, Space snaps window, C copies #HEX, Esc cancels."),
            NSMakeRect(pad, y, bw, 18), 12, NO);
    y += 30;

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, L(@"语言与启动", @"Language & Startup"), NSMakeRect(pad, y, 240, 20), 14, YES);
    y += 28;
    caption(body, L(@"界面语言 / Language", @"Interface Language"), NSMakeRect(pad, y + 2, 220, 20),
            13, NO)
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
    langSeg.frame = NSMakeRect(W - pad - 186, y, 186, 22);
    [body addSubview:langSeg];
    y += 34;
    if (@available(macOS 13.0, *)) {
        BOOL isAppBundle = [NSBundle.mainBundle.bundlePath hasSuffix:@".app"];
        caption(body, L(@"登录 macOS 时自动启动 AgentReview", @"Launch AgentReview at login"),
                NSMakeRect(pad, y, 320, 20), 13, NO)
            .textColor = NSColor.labelColor;
        NSSwitch *loginSw = [[NSSwitch alloc] initWithFrame:NSMakeRect(W - pad - 42, y - 2, 42, 24)];
        loginSw.enabled = isAppBundle;
        loginSw.toolTip = isAppBundle ? L(@"开机自动启动菜单栏客户端", @"Launch menu bar app at login")
                                      : L(@"仅从 .app 包运行时可用", @"Requires .app bundle");
        loginSw.state = (isAppBundle && SMAppService.mainAppService.status == SMAppServiceStatusEnabled)
                            ? NSControlStateValueOn
                            : NSControlStateValueOff;
        loginSw.target = self;
        loginSw.action = @selector(toggleLaunchAtLogin:);
        [body addSubview:loginSw];
        y += 34;
    }

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, L(@"存储与自动清理", @"Storage & Auto-Cleanup"), NSMakeRect(pad, y, 260, 20), 14,
            YES);
    y += 28;
    NSString *usedStr = self.storageStats[@"formatted_size"] ?: @"--";
    NSInteger recCnt = [self.storageStats[@"review_count"] integerValue];
    NSInteger retDays =
        self.storageStats[@"retention_days"] ? [self.storageStats[@"retention_days"] integerValue]
                                             : 30;
    NSString *storageLine = [NSString
        stringWithFormat:L(@"本地缓存：%@ · %ld 条历史记录", @"Local storage: %@ · %ld record(s)"),
                         usedStr, (long)recCnt];
    caption(body, storageLine, NSMakeRect(pad, y + 2, bw - 210, 20), 13, NO).textColor =
        NSColor.labelColor;
    NSButton *clearAllBtn = control(body, L(@"清空全部", @"Clear All"),
                                    NSMakeRect(W - pad - 84, y - 2, 84, 26), self,
                                    @selector(clearAllHistoryNow:));
    clearAllBtn.enabled = !self.pruningStorage && recCnt > 0;
    NSButton *pruneBtn = control(body,
                                 self.pruningStorage ? L(@"清理中…", @"Cleaning…")
                                                     : L(@"立即清理", @"Clean Expired"),
                                 NSMakeRect(W - pad - 186, y - 2, 96, 26), self,
                                 @selector(pruneExpiredNow:));
    pruneBtn.enabled = !self.pruningStorage;
    y += 34;

    caption(body, L(@"自动清理过时记录", @"Auto-delete expired after"),
            NSMakeRect(pad, y + 2, 190, 20), 13, NO)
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
    NSInteger retIdx = 2; // 30d default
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
    retSeg.frame = NSMakeRect(W - pad - 244, y, 244, 22);
    [body addSubview:retSeg];
    y += 34;

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, L(@"版本与更新", @"Version & Updates"), NSMakeRect(pad, y, 240, 20), 14, YES);
    y += 28;
    NSString *curVer =
        self.updateInfo[@"current"] ?: self.appVersion
            ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"]
            ?: @"0.5.0";
    BOOL hasUpd = [self.updateInfo[@"has_update"] boolValue];
    BOOL canAuto = [self.updateInfo[@"can_auto_update"] boolValue];
    NSString *latestVer = self.updateInfo[@"latest"] ?: @"";
    NSString *updErr = self.updateInfo[@"error"] ?: @"";
    NSString *verLine = [NSString stringWithFormat:L(@"当前版本 v%@", @"Version v%@"), curVer];
    caption(body, verLine, NSMakeRect(pad, y + 1, 138, 20), 13.5, NO).textColor =
        NSColor.labelColor;
    if (self.updatingApp) {
        pillBadge(body, L(@"正在更新…", @"Updating…"), NSMakeRect(pad + 142, y + 1, 78, 20),
                  NSColor.controlAccentColor,
                  [NSColor.controlAccentColor colorWithAlphaComponent:0.15]);
    } else if (self.checkingUpdate) {
        pillBadge(body, L(@"检查中…", @"Checking…"), NSMakeRect(pad + 142, y + 1, 74, 20),
                  NSColor.secondaryLabelColor,
                  [NSColor.quaternaryLabelColor colorWithAlphaComponent:0.20]);
    } else if (hasUpd && latestVer.length) {
        NSString *badgeTxt = [NSString stringWithFormat:L(@"新版本 v%@", @"New v%@"), latestVer];
        pillBadge(body, badgeTxt, NSMakeRect(pad + 142, y + 1, 96, 20),
                  NSColor.controlAccentColor,
                  [NSColor.controlAccentColor colorWithAlphaComponent:0.16]);
    } else if (updErr.length) {
        pillBadge(body, L(@"检查失败", @"Check Failed"), NSMakeRect(pad + 142, y + 1, 82, 20),
                  NSColor.systemOrangeColor,
                  [NSColor.systemOrangeColor colorWithAlphaComponent:0.15]);
    } else if (self.updateInfo) {
        pillBadge(body, L(@"已是最新", @"Up to Date"), NSMakeRect(pad + 142, y + 1, 74, 20),
                  NSColor.systemGreenColor,
                  [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
    }
    CGFloat rx = W - pad;
    if (hasUpd) {
        NSButton *actBtn = control(body,
                                   canAuto ? L(@"立即更新", @"Update Now")
                                           : L(@"打开发布页", @"Open Release"),
                                   NSMakeRect(rx - 98, y - 3, 98, 28), self,
                                   canAuto ? @selector(performUpdate:) : @selector(openReleasePage:));
        actBtn.bezelColor = NSColor.controlAccentColor;
        actBtn.enabled = !self.updatingApp && !self.checkingUpdate;
        rx -= 106;
        if (canAuto) {
            NSButton *relBtn = control(body, L(@"发布页", @"Notes"),
                                       NSMakeRect(rx - 68, y - 3, 68, 28), self,
                                       @selector(openReleasePage:));
            relBtn.enabled = !self.updatingApp;
            rx -= 76;
        }
    }
    NSButton *chkBtn = control(body, L(@"检查更新", @"Check Updates"),
                               NSMakeRect(rx - 96, y - 3, 96, 28), self,
                               @selector(checkUpdateNow:));
    chkBtn.enabled = !self.checkingUpdate && !self.updatingApp;
    y += 32;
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
    caption(body, updHint, NSMakeRect(pad, y, bw, 18), 12, NO);
    y += 28;
    body.frame = NSMakeRect(0, 0, W, MAX(scroll.bounds.size.height, y + 10));

    rule(v, 0, footY, W, 1);
    NSString *envInfo = [NSString
        stringWithFormat:L(@"FFmpeg: %@ · 更改系统权限后可能需要重启",
                           @"FFmpeg: %@ · Relaunch after changing macOS permissions"),
                         self.hasFfmpeg ? L(@"已就绪", @"Ready")
                                        : L(@"未安装（录屏将保存为 .mov）", @"Not installed")];
    caption(v, envInfo, NSMakeRect(pad, footY + 21, bw - 134, 20), 12.5, NO);
    control(v, L(@"重启应用", @"Relaunch"), NSMakeRect(W - pad - 118, footY + 16, 118, 30), self,
            @selector(relaunch:));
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
        }
        if (self.showingSettings)
            [self general:nil];
      });
    });
}
