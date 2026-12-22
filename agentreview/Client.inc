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
    NSTextField *small = caption(side, @"接收批注", NSMakeRect(18, 18, 120, 17), 11.5, YES);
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
                            @selector(showHistory:), 0, self.showingHistory, @"最近发送");
    NSImageView *clock = [NSImageView
        imageViewWithImage:[NSImage imageWithSystemSymbolName:@"clock.arrow.circlepath"
                                     accessibilityDescription:nil]];
    clock.frame = NSMakeRect(10, 9, 18, 18);
    clock.contentTintColor =
        self.showingHistory ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
    [hist addSubview:clock];
    NSTextField *histLbl =
        caption(hist, @"最近发送", NSMakeRect(36, 9, 130, 19), 13, self.showingHistory);
    histLbl.textColor = NSColor.labelColor;

    ARRow *general = choiceRow(side, NSMakeRect(10, footerTop + 52, 188, 37), self,
                               @selector(general:), 0, self.showingSettings, @"通用设置");
    NSImageView *gear = [NSImageView
        imageViewWithImage:[NSImage imageWithSystemSymbolName:@"gearshape"
                                     accessibilityDescription:nil]];
    gear.frame = NSMakeRect(10, 9, 18, 18);
    gear.contentTintColor =
        self.showingSettings ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
    [general addSubview:gear];
    NSTextField *genLbl =
        caption(general, @"通用设置", NSMakeRect(36, 9, 96, 19), 13, self.showingSettings);
    genLbl.textColor = NSColor.labelColor;
    if ([self.updateInfo[@"has_update"] boolValue]) {
        pillBadge(general, @"新版本", NSMakeRect(132, 9, 46, 19), NSColor.controlAccentColor,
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
    caption(v, agent[@"name"], NSMakeRect(pad, 20, W - pad * 2 - 220, 30), 22, YES);
    caption(v, [NSString stringWithFormat:@"当前接收者 · %@", self.label ?: @"未连接"],
            NSMakeRect(pad, 54, W - pad * 2, 19), 12.5, NO);

    CGFloat footY = H - 64;
    rule(v, 0, footY, W, 1);
    self.notice = caption(v, @"", NSMakeRect(pad, footY + 21, W - pad * 2 - 140, 20), 12.5, NO);
    self.connect = control(v, @"设为接收者", NSMakeRect(W - pad - 126, footY + 16, 126, 30), self,
                           @selector(bindClient:));
    self.connect.keyEquivalent = @"\r";
    self.connect.enabled = NO;

    if (getenv("AR_MANUAL_ONLY")) {
        self.notice.stringValue = @"本次以仅复制模式启动";
        return;
    }
    if (manual || online) {
        caption(v, manual ? @"复制到剪贴板（结构化 Markdown）" : @"在原对话中接收一批批注",
                NSMakeRect(pad, 132, W - pad * 2, 24), 16, YES);
        caption(v,
                manual ? @"发送时复制含截图路径、元素路径与 OCR 的 Markdown，直接粘贴到任意 AI 即可。"
                       : @"此连接仅在对方等待期间有效，超时后请在原对话重新执行 listen。",
                NSMakeRect(pad, 166, W - pad * 2, 22), 13, NO);
        if ([agent[@"mode"] length])
            caption(v, agent[@"mode"], NSMakeRect(pad, 198, W - pad * 2, 20), 12.5, NO);
        self.connect.enabled = YES;
        return;
    }
    CGFloat rightX = W - pad;
    if (![key isEqual:@"t3"]) {
        rightX -= 92;
        control(v, @"新对话…", NSMakeRect(rightX, 22, 92, 28), self, @selector(newClientSession:));
    }
    if ([key isEqual:@"gemini"]) {
        rightX -= 104;
        control(v, @"指定会话…", NSMakeRect(rightX, 22, 96, 28), self, @selector(geminiSession:));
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
    [self drawSidebar];
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width;
    v.subviews = @[];
    caption(v, @"最近发送", NSMakeRect(28, 20, 300, 30), 22, YES);
    self.notice = caption(v, @"正在加载最近批注记录…", NSMakeRect(28, 60, W - 56, 20), 13, NO);
    [self clientRequest:@{@"client" : @"history", @"limit" : @30}
                   done:^(NSDictionary *reply) {
                     self.historyItems = reply[@"items"] ?: @[];
                     [self drawHistory];
                   }];
}
- (void)drawHistory {
    if (!self.detail || !self.showingHistory)
        return;
    NSView *v = self.detail;
    CGFloat W = v.bounds.size.width, H = v.bounds.size.height, pad = 28;
    v.subviews = @[];
    caption(v, @"最近发送", NSMakeRect(pad, 20, 260, 30), 22, YES);
    caption(v, @"查看近期批注送达状态，随时重新复制结构化 Markdown", NSMakeRect(pad, 54, W - pad * 2 - 90, 19),
            12.5, NO);
    control(v, @"刷新", NSMakeRect(W - pad - 68, 22, 68, 28), self, @selector(showHistory:));

    CGFloat listH = MAX(140, H - 104);
    NSScrollView *list = scroller(v, NSMakeRect(pad, 88, W - pad * 2, listH));
    NSView *doc = list.documentView;
    CGFloat rowW = W - pad * 2 - 4;
    NSInteger n = 0;
    for (NSDictionary *item in self.historyItems) {
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 68, rowW, 63), self, @selector(copyHistoryRow:),
                             n, NO, item[@"name"]);
        NSString *title = item[@"preview"];
        if (!title.length)
            title = item[@"name"] ?: @"桌面批注";
        caption(r, title, NSMakeRect(12, 8, rowW - 186, 20), 13.5, YES);

        NSString *statusLabel = @"已记录";
        NSColor *statusColor = NSColor.secondaryLabelColor;
        if ([item[@"completed"] boolValue]) {
            statusLabel = @"已完成";
            statusColor = NSColor.systemGreenColor;
        } else if ([item[@"delivery"] isEqual:@"sent"] || [item[@"delivery"] isEqual:@"launched"]) {
            statusLabel = @"已送达";
            statusColor = NSColor.systemBlueColor;
        } else if ([item[@"delivery"] isEqual:@"local"]) {
            statusLabel = @"已复制";
            statusColor = NSColor.secondaryLabelColor;
        } else if ([item[@"delivery"] isEqual:@"blocked"] || [item[@"delivery"] isEqual:@"uncertain"]) {
            statusLabel = @"待确认";
            statusColor = NSColor.systemOrangeColor;
        }
        pillBadge(r, statusLabel, NSMakeRect(rowW - 168, 21, 56, 20), statusColor,
                  [statusColor colorWithAlphaComponent:0.14]);
        NSButton *cpBtn = control(r, @"复制 MD", NSMakeRect(rowW - 104, 18, 92, 26), self,
                                  @selector(copyHistoryRow:));
        cpBtn.tag = n;
        cpBtn.identifier = @"copyBtn";

        NSMutableArray *meta = [NSMutableArray array];
        if ([item[@"agent"] length])
            [meta addObject:item[@"agent"]];
        if ([item[@"count"] integerValue] > 0)
            [meta addObject:[NSString stringWithFormat:@"%ld 条", (long)[item[@"count"] integerValue]]];
        NSString *tStr = relativeTimeText([item[@"created"] doubleValue]);
        if (tStr.length)
            [meta addObject:tStr];
        if ([item[@"delivery_error"] length])
            r.toolTip = item[@"delivery_error"];
        caption(r, [meta componentsJoinedByString:@" · "], NSMakeRect(12, 34, rowW - 188, 17), 11.5,
                NO);
        n++;
    }
    doc.frame = NSMakeRect(0, 0, W - pad * 2, MAX(listH, n * 68));
    if (!n)
        caption(doc, @"还没有发送过批注，按 ⌥⇧A 开始第一次桌面批注吧。",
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
    targetBtn.title = @"已复制 ✓";
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1.5 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
      if ([targetBtn.title isEqual:@"已复制 ✓"])
          targetBtn.title = @"复制 MD";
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
    caption(v, @"通用设置", NSMakeRect(pad, 20, 420, 30), 22, YES);

    CGFloat footY = H - 64;
    NSScrollView *scroll = scroller(v, NSMakeRect(0, 62, W, MAX(120, footY - 64)));
    NSView *body = scroll.documentView;
    CGFloat bw = W - pad * 2;
    CGFloat y = 8;

    caption(body, @"悬浮条", NSMakeRect(pad, y, 300, 20), 14, YES);
    y += 28;
    NSSwitch *toggle = [[NSSwitch alloc] initWithFrame:NSMakeRect(W - pad - 42, y - 2, 42, 24)];
    toggle.state =
        self.dockEnabled && !self.dockDismissed ? NSControlStateValueOn : NSControlStateValueOff;
    toggle.target = self;
    toggle.action = @selector(toggleDockEnabled:);
    [body addSubview:toggle];
    caption(body, @"自动显示在当前应用上方", NSMakeRect(pad, y, 360, 20), 13.5, NO).textColor =
        NSColor.labelColor;
    y += 34;
    caption(body, @"拖动左侧六个点调整位置", NSMakeRect(pad, y + 4, 360, 18), 12.5, NO);
    control(body, @"恢复自动定位", NSMakeRect(W - pad - 124, y - 2, 124, 28), self,
            @selector(resetPlacement:));
    y += 40;

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, @"系统权限", NSMakeRect(pad, y, 330, 20), 14, YES);
    y += 28;
    for (int i = 0; i < 2; i++) {
        BOOL ok = i ? AXIsProcessTrusted() : CGPreflightScreenCaptureAccess();
        caption(body, i ? @"辅助功能 · 识别元素、层级与窗口" : @"屏幕录制 · 截图、OCR 与选区录屏",
                NSMakeRect(pad, y, bw - 196, 20), 13.5, NO)
            .textColor = NSColor.labelColor;
        if (ok) {
            pillBadge(body, @"已授权", NSMakeRect(W - pad - 62, y, 62, 20), NSColor.systemGreenColor,
                      [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
        } else {
            pillBadge(body, @"未授权", NSMakeRect(W - pad - 190, y, 56, 20), NSColor.systemOrangeColor,
                      [NSColor.systemOrangeColor colorWithAlphaComponent:0.15]);
            control(body, @"打开系统设置", NSMakeRect(W - pad - 124, y - 4, 124, 28), self,
                    i ? @selector(access:) : @selector(openScreenSettings:));
        }
        y += 38;
    }

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, @"快捷键与效率", NSMakeRect(pad, y, 330, 20), 14, YES);
    y += 28;
    caption(body, @"点选 / 框选批注", NSMakeRect(pad, y + 1, 118, 20), 13, NO).textColor =
        NSColor.labelColor;
    CGFloat kx = pad + 122;
    for (NSString *k in @[ @"⌥", @"⇧", @"A" ]) {
        ARPillView *c = keyCap(body, k, kx, y);
        kx = NSMaxX(c.frame) + 4;
    }
    caption(body, @"选区录屏", NSMakeRect(kx + 20, y + 1, 64, 20), 13, NO).textColor =
        NSColor.labelColor;
    kx += 88;
    for (NSString *k in @[ @"⌥", @"⇧", @"R" ]) {
        ARPillView *c = keyCap(body, k, kx, y);
        kx = NSMaxX(c.frame) + 4;
    }
    y += 32;
    caption(body, @"框选时按 Tab / ↑ 或滚轮扩大到父容器，按 Space 选整窗，Esc 取消。",
            NSMakeRect(pad, y, bw, 18), 12, NO);
    y += 30;

    rule(body, pad, y, bw, 1);
    y += 16;
    caption(body, @"环境与启动", NSMakeRect(pad, y, 240, 20), 14, YES);
    y += 28;
    if (@available(macOS 13.0, *)) {
        BOOL isAppBundle = [NSBundle.mainBundle.bundlePath hasSuffix:@".app"];
        caption(body, @"登录 macOS 时自动启动 AgentReview", NSMakeRect(pad, y, 320, 20), 13, NO)
            .textColor = NSColor.labelColor;
        NSSwitch *loginSw = [[NSSwitch alloc] initWithFrame:NSMakeRect(W - pad - 42, y - 2, 42, 24)];
        loginSw.enabled = isAppBundle;
        loginSw.toolTip = isAppBundle ? @"开机自动启动菜单栏客户端" : @"仅从 .app 包运行时可用";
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
    caption(body, @"版本与更新", NSMakeRect(pad, y, 240, 20), 14, YES);
    y += 28;
    NSString *curVer =
        self.updateInfo[@"current"] ?: self.appVersion
            ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"]
            ?: @"0.4.1";
    BOOL hasUpd = [self.updateInfo[@"has_update"] boolValue];
    BOOL canAuto = [self.updateInfo[@"can_auto_update"] boolValue];
    NSString *latestVer = self.updateInfo[@"latest"] ?: @"";
    NSString *updErr = self.updateInfo[@"error"] ?: @"";
    NSString *verLine = [NSString stringWithFormat:@"当前版本 v%@", curVer];
    caption(body, verLine, NSMakeRect(pad, y + 1, 138, 20), 13.5, NO).textColor =
        NSColor.labelColor;
    if (self.updatingApp) {
        pillBadge(body, @"正在更新…", NSMakeRect(pad + 142, y + 1, 78, 20),
                  NSColor.controlAccentColor,
                  [NSColor.controlAccentColor colorWithAlphaComponent:0.15]);
    } else if (self.checkingUpdate) {
        pillBadge(body, @"检查中…", NSMakeRect(pad + 142, y + 1, 68, 20),
                  NSColor.secondaryLabelColor,
                  [NSColor.quaternaryLabelColor colorWithAlphaComponent:0.20]);
    } else if (hasUpd && latestVer.length) {
        NSString *badgeTxt = [NSString stringWithFormat:@"新版本 v%@", latestVer];
        pillBadge(body, badgeTxt, NSMakeRect(pad + 142, y + 1, 96, 20),
                  NSColor.controlAccentColor,
                  [NSColor.controlAccentColor colorWithAlphaComponent:0.16]);
    } else if (updErr.length) {
        pillBadge(body, @"检查失败", NSMakeRect(pad + 142, y + 1, 68, 20),
                  NSColor.systemOrangeColor,
                  [NSColor.systemOrangeColor colorWithAlphaComponent:0.15]);
    } else if (self.updateInfo) {
        pillBadge(body, @"已是最新", NSMakeRect(pad + 142, y + 1, 68, 20),
                  NSColor.systemGreenColor,
                  [NSColor.systemGreenColor colorWithAlphaComponent:0.15]);
    }
    CGFloat rx = W - pad;
    if (hasUpd) {
        NSButton *actBtn = control(body, canAuto ? @"立即更新" : @"打开发布页",
                                   NSMakeRect(rx - 96, y - 3, 96, 28), self,
                                   canAuto ? @selector(performUpdate:) : @selector(openReleasePage:));
        actBtn.bezelColor = NSColor.controlAccentColor;
        actBtn.enabled = !self.updatingApp && !self.checkingUpdate;
        rx -= 104;
        if (canAuto) {
            NSButton *relBtn = control(body, @"发布页", NSMakeRect(rx - 68, y - 3, 68, 28), self,
                                       @selector(openReleasePage:));
            relBtn.enabled = !self.updatingApp;
            rx -= 76;
        }
    }
    NSButton *chkBtn = control(body, @"检查更新", NSMakeRect(rx - 86, y - 3, 86, 28), self,
                               @selector(checkUpdateNow:));
    chkBtn.enabled = !self.checkingUpdate && !self.updatingApp;
    y += 32;
    NSString *updHint = @"从 GitHub Releases 检测新版本，支持原地自动更新与重启。";
    if (self.updatingApp) {
        updHint = @"正在拉取最新代码、同步依赖并重编应用，请稍候…";
    } else if (updErr.length) {
        updHint = updErr;
    } else if (hasUpd && [self.updateInfo[@"dirty"] boolValue]) {
        updHint = @"检测到本地仓库有未提交修改，为保护改动请手动 git pull 或打开发布页。";
    } else if (hasUpd && canAuto) {
        updHint = [NSString stringWithFormat:@"发现 v%@，点击「立即更新」将原地升级并自动重启。",
                                             latestVer];
    }
    caption(body, updHint, NSMakeRect(pad, y, bw, 18), 12, NO);
    y += 28;
    body.frame = NSMakeRect(0, 0, W, MAX(scroll.bounds.size.height, y + 10));

    rule(v, 0, footY, W, 1);
    NSString *envInfo = [NSString
        stringWithFormat:@"FFmpeg: %@ · 更改系统权限后可能需要重启",
                         self.hasFfmpeg ? @"已就绪" : @"未安装（录屏将保存为 .mov）"];
    caption(v, envInfo, NSMakeRect(pad, footY + 21, bw - 134, 20), 12.5, NO);
    control(v, @"重启应用", NSMakeRect(W - pad - 118, footY + 16, 118, 30), self,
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
