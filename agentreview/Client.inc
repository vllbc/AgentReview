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
            initWithContentRect:NSMakeRect(0, 0, 824, 550)
                      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                NSWindowStyleMaskMiniaturizable
                        backing:NSBackingStoreBuffered
                          defer:NO];
        self.client.title = @"AgentReview";
        self.client.releasedWhenClosed = NO;
        self.client.delegate = self;
        [self.client center];
        [self.client setFrameAutosaveName:@"AgentReviewClient"];
        ARStack *root = [[ARStack alloc] initWithFrame:NSMakeRect(0, 0, 824, 550)];
        self.client.contentView = root;
        self.sidebar = [[ARSidebar alloc] initWithFrame:NSMakeRect(0, 0, 206, 550)];
        [root addSubview:self.sidebar];
        self.detail = [[ARSheet alloc] initWithFrame:NSMakeRect(206, 0, 618, 550)];
        [root addSubview:self.detail];
        rule(root, 205, 0, 1, 550);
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
    self.agentRows = @[];
    self.selectedAgent = nil;
    [self drawSidebar];
    self.detail.subviews = @[];
    self.notice = caption(self.detail, @"正在检测本机 Agent…", NSMakeRect(32, 36, 540, 22), 14, NO);
    [self clientRequest:@{@"client" : @"catalog", @"target" : self.target ?: @""}
                   done:^(NSDictionary *data) {
                     self.agentRows = data[@"agents"];
                     self.activeAgent = data[@"active"];
                     self.activeSession = data[@"session"];
                     if (self.showingSettings) {
                         [self drawSidebar];
                         return;
                     }
                     NSDictionary *first = self.agentRows.firstObject;
                     for (NSDictionary *item in self.agentRows)
                         if ([item[@"id"] isEqual:self.activeAgent])
                             first = item;
                     [self displayAgent:first];
                   }];
}
- (void)drawSidebar {
    NSView *side = self.sidebar;
    side.subviews = @[];
    NSTextField *small = caption(side, @"接收批注", NSMakeRect(19, 21, 114, 17), 12, YES);
    small.textColor = NSColor.secondaryLabelColor;
    NSButton *refresh =
        control(side, @"", NSMakeRect(159, 13, 32, 29), self, @selector(refreshCatalog:));
    refresh.image = [NSImage imageWithSystemSymbolName:@"arrow.clockwise"
                              accessibilityDescription:@"刷新"];
    refresh.bordered = NO;
    refresh.toolTip = @"重新检测 Agent 和在线对话";
    NSScrollView *list = scroller(side, NSMakeRect(9, 48, 188, 436));
    list.documentView.frame = NSMakeRect(0, 0, 188, MAX(436, 42 * self.agentRows.count));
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
        BOOL selected = !self.showingSettings && [key isEqual:self.selectedAgent[@"id"]];
        ARRow *row = choiceRow(list.documentView, NSMakeRect(0, n * 42, 186, 39), self,
                               @selector(selectAgent:), n, selected, item[@"name"]);
        NSImageView *icon = [NSImageView
            imageViewWithImage:[NSImage imageWithSystemSymbolName:symbols[key]
                                                                      ?: @"dot.radiowaves.left.and.right"
                                         accessibilityDescription:nil]];
        icon.frame = NSMakeRect(11, 10, 19, 19);
        icon.contentTintColor = selected ? NSColor.controlAccentColor : NSColor.secondaryLabelColor;
        [row addSubview:icon];
        NSTextField *name = caption(row, item[@"name"], NSMakeRect(39, 10, 121, 20), 13, selected);
        name.textColor = NSColor.labelColor;
        if ([key isEqual:self.activeAgent])
            caption(row, @"●", NSMakeRect(164, 11, 16, 17), 11, YES).textColor =
                NSColor.systemGreenColor;
        if (selected)
            [row scrollRectToVisible:row.bounds];
        n++;
    }
    rule(side, 16, 490, 174, 1);
    ARRow *general = choiceRow(side, NSMakeRect(9, 499, 186, 39), self, @selector(general:), 0,
                               self.showingSettings, @"通用设置");
    NSImageView *gear = [NSImageView imageViewWithImage:[NSImage imageWithSystemSymbolName:@"gearshape"
                                                                  accessibilityDescription:nil]];
    gear.frame = NSMakeRect(11, 10, 19, 19);
    [general addSubview:gear];
    caption(general, @"通用设置", NSMakeRect(39, 10, 128, 21), 13, YES);
}
- (void)selectAgent:(NSButton *)btn {
    if (!self.binding)
        [self displayAgent:self.agentRows[btn.tag]];
}
- (void)displayAgent:(NSDictionary *)agent {
    self.loadID++;
    self.showingSettings = NO;
    self.selectedAgent = agent;
    self.folder = nil;
    self.chosen = nil;
    self.sessions = @[];
    self.search = nil;
    [self drawSidebar];
    NSView *v = self.detail;
    v.subviews = @[];
    NSString *key = agent[@"id"];
    BOOL manual = [key isEqual:@"manual"], online = [key hasPrefix:@"online:"];
    caption(v, agent[@"name"], NSMakeRect(28, 23, 386, 34), 23, YES);
    caption(v, [NSString stringWithFormat:@"当前接收者   %@", self.label ?: @"未连接"],
            NSMakeRect(28, 60, 554, 21), 13, NO);
    rule(v, 0, 475, 618, 1);
    self.notice = caption(v, @"", NSMakeRect(28, 499, 413, 23), 13, NO);
    self.connect =
        control(v, @"设为接收者", NSMakeRect(452, 490, 144, 39), self, @selector(bindClient:));
    self.connect.keyEquivalent = @"\r";
    self.connect.enabled = NO;
    if (getenv("AR_MANUAL_ONLY")) {
        self.notice.stringValue = @"本次以仅复制模式启动";
        return;
    }
    if (manual || online) {
        caption(v, manual ? @"复制到剪贴板" : @"在原对话中接收一批批注", NSMakeRect(28, 151, 550, 25),
                17, YES);
        caption(v,
                manual ? @"发送时复制批注指令，粘贴到任意本机 AI 对话即可。"
                       : @"此连接仅在对方等待期间有效，超时后请重新连接。",
                NSMakeRect(28, 189, 550, 24), 14, NO);
        if (manual && [agent[@"mode"] length])
            caption(v, agent[@"mode"], NSMakeRect(28, 226, 555, 23), 13, NO);
        self.connect.enabled = YES;
        return;
    }
    if ([key isEqual:@"gemini"]) {
        control(v, @"指定会话…", NSMakeRect(364, 23, 116, 34), self, @selector(geminiSession:));
    }
    if (![key isEqual:@"t3"]) {
        control(v, @"新对话…", NSMakeRect(482, 23, 113, 34), self, @selector(newClientSession:));
    }
    self.search = [[NSSearchField alloc] initWithFrame:NSMakeRect(28, 96, 408, 27)];
    self.search.placeholderString = @"搜索对话、项目或编号";
    self.search.delegate = self;
    [v addSubview:self.search];
    self.folderButton =
        control(v, @"选择项目…", NSMakeRect(444, 92, 151, 35), self, @selector(filterFolder:));
    self.conversations = scroller(v, NSMakeRect(23, 139, 574, 324));
    self.notice.stringValue = @"正在读取最近对话…";
    [self loadSessions];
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
                     self.sessions = reply[@"sessions"];
                     self.notice.stringValue =
                         [NSString stringWithFormat:@"%@    ·    %lu 个对话",
                                                    [self.selectedAgent[@"id"] isEqual:@"agy"]
                                                        ? @"T3 与独立 agy"
                                                        : self.selectedAgent[@"mode"],
                                                    (unsigned long)self.sessions.count];
                     [self drawSessions];
                   }];
}
- (void)controlTextDidChange:(NSNotification *)note {
    if (!self.binding && note.object == self.search) {
        self.chosen = nil;
        self.connect.enabled = NO;
        self.notice.stringValue = self.selectedAgent[@"mode"];
        [self drawSessions];
    }
}
- (void)drawSessions {
    NSView *doc = self.conversations.documentView;
    doc.subviews = @[];
    NSString *q = self.search.stringValue;
    NSInteger n = 0, idx = 0;
    for (NSDictionary *item in self.sessions) {
        NSInteger tag = idx++;
        BOOL hosted = [item[@"source"] isEqual:@"t3"];
        NSString *route = hosted ? @"t3" : self.selectedAgent[@"id"];
        NSString *provider = item[@"provider"] ?: @"";
        NSString *text = [NSString stringWithFormat:@"%@ %@ %@ %@ %@", item[@"title"], item[@"project"],
                                                    item[@"id"], route, provider];
        if (q.length && ![text localizedCaseInsensitiveContainsString:q])
            continue;
        BOOL active = [self.activeAgent isEqual:route] && [self.activeSession isEqual:item[@"id"]];
        ARRow *r = choiceRow(doc, NSMakeRect(0, n * 62, 558, 59), self, @selector(selectSession:), tag,
                             [self.chosen isEqual:item], item[@"title"]);
        caption(r, item[@"title"], NSMakeRect(14, 8, 442, 20), 14, YES);
        NSString *sid = item[@"id"];
        NSString *shortID = [sid substringFromIndex:sid.length > 8 ? sid.length - 8 : 0];
        NSString *project = [route isEqual:@"agy"]
                                ? @"独立 agy · 发送前选择工作目录"
                                : [item[@"project"] stringByAbbreviatingWithTildeInPath];
        if (hosted)
            project =
                [NSString stringWithFormat:@"T3 Code · %@%@ · %@", provider,
                                           [item[@"settled"] boolValue] ? @" · 已结束" : @"", project];
        caption(r, [NSString stringWithFormat:@"%@   ·   %@", shortID, project],
                NSMakeRect(14, 32, 514, 18), 12, NO);
        if (active)
            caption(r, @"使用中", NSMakeRect(486, 10, 64, 18), 12, YES).textColor =
                NSColor.systemGreenColor;
        r.toolTip = text;
        n++;
    }
    doc.frame = NSMakeRect(0, 0, 574, MAX(324, n * 62));
    if (!n)
        caption(doc, q.length ? @"没有匹配的对话" : @"没有可用对话，请切换项目或选择其他 Agent。",
                NSMakeRect(14, 36, 530, 24), 14, NO);
}
- (void)selectSession:(NSButton *)sender {
    if (self.binding)
        return;
    self.chosen = self.sessions[sender.tag];
    self.connect.enabled = YES;
    self.notice.textColor = NSColor.secondaryLabelColor;
    self.notice.stringValue = [self.chosen[@"settled"] boolValue] ? @"发送后将继续这条已结束的 T3 对话"
                                                                  : self.chosen[@"title"];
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
        [self updateLabel];
        self.activeAgent = route;
        self.activeSession = session;
        [self displayAgent:self.selectedAgent];
        self.notice.textColor = NSColor.systemGreenColor;
        self.notice.stringValue = @"已切换 · 现在可以关闭窗口并批注";
      });
    });
}
- (void)general:(id)sender {
    if (self.binding)
        return;
    if (self.agentRows.count)
        self.loadID++;
    self.showingSettings = YES;
    [self drawSidebar];
    NSView *v = self.detail;
    v.subviews = @[];
    caption(v, @"通用设置", NSMakeRect(28, 23, 420, 34), 23, YES);
    caption(v, @"悬浮条", NSMakeRect(28, 87, 300, 25), 16, YES);
    NSSwitch *toggle = [[NSSwitch alloc] initWithFrame:NSMakeRect(532, 118, 54, 27)];
    toggle.state =
        self.dockEnabled && !self.dockDismissed ? NSControlStateValueOn : NSControlStateValueOff;
    toggle.target = self;
    toggle.action = @selector(toggleDockEnabled:);
    [v addSubview:toggle];
    caption(v, @"自动显示在当前应用上方", NSMakeRect(28, 120, 410, 22), 14, YES);
    caption(v, @"拖动左侧六个点调整位置", NSMakeRect(28, 162, 400, 20), 13, NO);
    control(v, @"恢复自动定位", NSMakeRect(447, 153, 148, 34), self, @selector(resetPlacement:));
    rule(v, 28, 204, 562, 1);
    caption(v, @"系统权限", NSMakeRect(28, 224, 330, 25), 16, YES);
    for (int i = 0; i < 2; i++) {
        BOOL ok = i ? AXIsProcessTrusted() : CGPreflightScreenCaptureAccess();
        CGFloat y = 259 + i * 48;
        caption(v, i ? @"辅助功能 · 识别元素和窗口" : @"屏幕录制 · 截图和录屏",
                NSMakeRect(28, y, 422, 23), 14, YES);
        if (ok)
            caption(v, @"✓  已授权", NSMakeRect(505, y, 90, 22), 13, YES).textColor =
                NSColor.systemGreenColor;
        else
            control(v, @"打开系统设置", NSMakeRect(448, y - 7, 146, 34), self,
                    i ? @selector(access:) : @selector(openScreenSettings:));
    }
    rule(v, 28, 350, 562, 1);
    caption(v, @"全局快捷键", NSMakeRect(28, 372, 330, 23), 16, YES);
    caption(v, @"点选或框选批注     ⌥ ⇧ A          选区录屏     ⌥ ⇧ R", NSMakeRect(28, 409, 550, 23), 14,
            NO);
    rule(v, 0, 475, 618, 1);
    caption(v, @"更改系统权限后，可能需要重启应用。", NSMakeRect(28, 499, 404, 25), 13, NO);
    control(v, @"重启应用", NSMakeRect(465, 490, 130, 37), self, @selector(relaunch:));
}
