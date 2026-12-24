// Durable queue storage and recovery, included inside Desk.
- (NSArray *)matchingQueue:(BOOL)recover {
    NSMutableArray *group = [NSMutableArray array];
    NSString *destination = [self currentDestination];
    NSString *reviewId = [self currentReviewId];
    NSString *request = nil;
    if (recover) {
        for (NSDictionary *item in self.queue) {
            NSString *itemRid = [item[@"review_context"][@"review_id"] isKindOfClass:NSString.class]
                                    ? item[@"review_context"][@"review_id"]
                                    : @"";
            if ([item[@"target"] isEqual:destination] && [itemRid isEqual:reviewId] && item[@"request_id"]) {
                request = item[@"request_id"];
                break;
            }
        }
    }
    for (NSDictionary *item in self.queue) {
        NSString *itemRid = [item[@"review_context"][@"review_id"] isKindOfClass:NSString.class]
                                ? item[@"review_context"][@"review_id"]
                                : @"";
        if ([item[@"target"] isEqual:destination] && [itemRid isEqual:reviewId] &&
            (request ? [request isEqual:item[@"request_id"]] : !item[@"request_id"]))
            [group addObject:item];
    }
    return group;
}
- (BOOL)saveQueueToDisk {
    NSString *path = queueStorePath();
    if (self.queueReadOnly || !arPrivateDirectory(supportDir())) {
        alert(L(@"待发队列受保护",@"Queue is protected"),
              L(@"无法安全读取旧队列。请检查文件权限并重新启动，现有数据没有被覆盖。",
                @"Check permissions and restart. The previous queue has not been overwritten."));
        return NO;
    }
    NSError *err = nil;
    NSString *dir = [supportDir() stringByAppendingPathComponent:@"queue-media"];
    NSFileManager *fm = NSFileManager.defaultManager;
    if ([[fm attributesOfItemAtPath:dir error:nil].fileType isEqual:NSFileTypeSymbolicLink] ||
        ![fm createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:&err] || !arPrivateDirectory(dir)) {
        alert(@"无法保存队列", err.localizedDescription ?: @"请检查队列目录");
        return NO;
    }
    NSMutableArray *index = [NSMutableArray array];
    NSMutableSet *keep = [NSMutableSet set];
    for (NSMutableDictionary *entry in self.queue) {
        if (!entry[@"media_id"]) entry[@"media_id"] = NSUUID.UUID.UUIDString;
        for (NSString *key in @[@"text",@"application",@"receiver_label"])
            if ([entry[key] isKindOfClass:NSString.class]) entry[key]=arRedactedText(entry[key]);
        NSMutableDictionary *row = [entry mutableCopy];
        [row removeObjectsForKeys:@[@"approved_context", @"ocr_text", @"source_candidates", @"element", @"element_label", @"document", @"url", @"window", @"raw_png", @"source_project", @"project"]];
        if (![entry[@"safe_queue"] boolValue]) [row removeObjectForKey:@"safe_baseline_png"];
        for (NSString *field in @[@"png", @"safe_baseline_png"]) {
            BOOL baseline = [field isEqual:@"safe_baseline_png"];
            NSString *idKey = baseline ? @"baseline_id" : @"media_id";
            NSString *storedKey = baseline ? @"stored_baseline" : @"stored_image";
            if (!row[field] && ![row[storedKey] boolValue]) continue;
            if (!row[idKey]) row[idKey] = entry[idKey] = NSUUID.UUID.UUIDString;
            if (![row[idKey] isKindOfClass:NSString.class] || ![[NSUUID alloc] initWithUUIDString:row[idKey]]) return NO;
            NSString *name = [row[idKey] stringByAppendingString:@".png"];
            NSString *file = [dir stringByAppendingPathComponent:name];
            NSString *digestKey=baseline ? @"baseline_digest" : @"image_digest";
            if (row[field]) {
                NSData *bytes=[row[field] isKindOfClass:NSData.class] ? row[field] :
                    [[NSData alloc] initWithBase64EncodedString:row[field] options:0];
                NSString *digest=arImageDigest(bytes);
                if (!digest || ![bytes writeToFile:file options:NSDataWritingAtomic error:&err]) {
                    alert(@"无法保存截图",err.localizedDescription ?: @"请检查磁盘空间和截图大小");
                    return NO;
                }
                chmod(file.fileSystemRepresentation,0600);
                row[digestKey]=digest;
            }
            [keep addObject:name];
            [row removeObjectForKey:field];
            row[storedKey] = @YES;
        }
        [index addObject:row];
    }
    NSData *data = [NSJSONSerialization isValidJSONObject:index]
        ? [NSJSONSerialization dataWithJSONObject:index options:0 error:&err] : nil;
    if (!data || ![data writeToFile:path options:NSDataWritingAtomic error:&err]) {
        alert(L(@"队列未保存", @"Queue not saved"),
              err.localizedDescription ?: L(@"请检查磁盘空间，暂勿退出", @"Check disk space before quitting"));
        return NO;
    }
    chmod(path.fileSystemRepresentation, 0600);
    // The index is committed. Release large base64 strings immediately and
    // use immutable attachment IDs over the private transport from now on.
    for (NSUInteger i=0;i<index.count;i++) {
        NSMutableDictionary *entry=self.queue[i];
        NSDictionary *row=index[i];
        for (NSString *key in @[@"stored_image",@"stored_baseline",@"image_digest",@"baseline_digest"])
            if (row[key]) entry[key]=row[key];
        [entry removeObjectsForKeys:@[@"png",@"safe_baseline_png",@"raw_png"]];
    }
    // Only retire files referenced by the previous successful commit. A broken
    // index or an interrupted migration must never turn all PNGs into garbage.
    for (NSString *name in self.persistedQueueFiles) {
        if (![keep containsObject:name] && [name.pathExtension isEqual:@"png"] &&
            [[NSUUID alloc] initWithUUIDString:name.stringByDeletingPathExtension])
            if (arPrivateFile([dir stringByAppendingPathComponent:name],128*1024*1024))
                [fm removeItemAtPath:[dir stringByAppendingPathComponent:name] error:nil];
    }
    self.persistedQueueFiles=keep;
    return YES;
}

// Validate the entire persisted shape before putting it in the UI. A single
// corrupted row may belong to an unconfirmed batch, so never send a subset.
- (BOOL)validSavedEntry:(id)item {
    if (![item isKindOfClass:NSDictionary.class]) return NO;
    for (NSString *k in @[@"target",@"text",@"video_path",@"receiver_label",@"application",
                          @"png",@"image_digest",@"baseline_digest",@"prepared_digest",@"draft_id"])
        if (item[k] && ![item[k] isKindOfClass:NSString.class]) return NO;
    for (NSString *k in @[@"media_id",@"baseline_id",@"request_id"])
        if (item[k] && (![item[k] isKindOfClass:NSString.class] || ![[NSUUID alloc] initWithUUIDString:item[k]]))
            return NO;
    for (NSString *k in @[@"stored_image",@"stored_baseline",@"minimal",@"evidence_reviewed",@"safe_queue",@"owned_recording",
                          @"duration_ms",@"mute",@"muted",@"trim_start",@"trim_end",@"trim_offset",@"masked_count"])
        if (item[k] && ![item[k] isKindOfClass:NSNumber.class]) return NO;
    if (item[@"review_context"]) {
        if (![item[@"review_context"] isKindOfClass:NSDictionary.class]) return NO;
        NSDictionary *rc = item[@"review_context"];
        if (![rc[@"review_id"] isKindOfClass:NSString.class] || ![rc[@"review_id"] length]) return NO;
    }
    if ([item[@"stored_image"] boolValue] && (!item[@"media_id"] || item[@"png"])) return NO;
    if ([item[@"stored_baseline"] boolValue] && !item[@"baseline_id"]) return NO;
    if ([item[@"video_path"] length])
        return !item[@"png"] && ![item[@"stored_image"] boolValue];
    if (![item[@"text"] length]) return NO;
    if ([item[@"stored_image"] boolValue]) return YES;
    if (![item[@"png"] length]) return NO;
    NSData *bytes=[[NSData alloc] initWithBase64EncodedString:item[@"png"] options:0];
    return bytes.length>=8 && bytes.length<=128*1024*1024 && !memcmp(bytes.bytes,"\x89PNG\r\n\x1a\n",8);
}

- (BOOL)preserveDamagedQueue:(NSArray *)validRows {
    NSFileManager *fm=NSFileManager.defaultManager;
    NSString *root=[supportDir() stringByAppendingPathComponent:@"queue-recovery"];
    if (![fm createDirectoryAtPath:root withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil] ||
        !arPrivateDirectory(root)) return NO;
    NSString *backup=[root stringByAppendingPathComponent:NSUUID.UUID.UUIDString];
    if (![fm createDirectoryAtPath:backup withIntermediateDirectories:NO attributes:@{NSFilePosixPermissions:@0700} error:nil])
        return NO;
    // Keep the original index intact until the replacement index is committed.
    NSString *copy=[backup stringByAppendingPathComponent:@"queue.json"];
    if (![fm copyItemAtPath:queueStorePath() toPath:copy error:nil]) return NO;
    chmod(copy.fileSystemRepresentation,0600);
    NSMutableSet *keep=[NSMutableSet set];
    for (NSDictionary *item in validRows) {
        for (NSString *key in @[@"media_id",@"baseline_id"])
            if (item[key]) [keep addObject:[item[key] lowercaseString]];
    }
    NSString *media=[supportDir() stringByAppendingPathComponent:@"queue-media"];
    if (arPrivateDirectory(media)) {
        for (NSString *name in [fm contentsOfDirectoryAtPath:media error:nil]) {
            NSString *stem=name.stringByDeletingPathExtension;
            NSString *file=[media stringByAppendingPathComponent:name];
            if ([name.pathExtension isEqual:@"png"] && [[NSUUID alloc] initWithUUIDString:stem] &&
                ![keep containsObject:stem.lowercaseString] && arPrivateFile(file,128*1024*1024))
                [fm moveItemAtPath:file toPath:[backup stringByAppendingPathComponent:name] error:nil];
        }
    }
    self.recoveryDirectory=backup;
    return YES;
}

- (void)loadQueueFromDisk {
    if (self.queue.count) return;
    NSString *path=queueStorePath();
    NSFileManager *fm=NSFileManager.defaultManager;
    struct stat st;
    if (lstat(path.fileSystemRepresentation,&st)!=0 && errno==ENOENT) return;
    if (!arPrivateDirectory(supportDir()) || !arPrivateFile(path,512*1024*1024)) {
        self.queueReadOnly=YES;
        return;
    }
    NSData *data=[NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:nil];
    if (!data) { self.queueReadOnly=YES; return; }
    id parsed=[NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    NSMutableArray *valid=[NSMutableArray array];
    BOOL damaged=![parsed isKindOfClass:NSArray.class];
    if (!damaged) {
        for (id row in parsed) {
            if ([self validSavedEntry:row]) [valid addObject:row];
            else damaged=YES;
        }
    }
    if (damaged) {
        NSIndexSet *inFlight=[valid indexesOfObjectsPassingTest:^BOOL(NSDictionary *item,NSUInteger idx,BOOL *stop){
            return item[@"request_id"]!=nil;
        }];
        [valid removeObjectsAtIndexes:inFlight];
        if (![self preserveDamagedQueue:valid]) { self.queueReadOnly=YES; return; }
    }
    BOOL migrate=damaged;
    NSMutableSet *persisted=[NSMutableSet set];
    for (NSDictionary *row in valid) @autoreleasepool {
        NSMutableDictionary *entry=[row mutableCopy];
        if (![arRedactedText(entry[@"text"]) isEqual:entry[@"text"] ?: @""]) migrate=YES;
        if (entry[@"png"] || entry[@"raw_png"] || entry[@"safe_baseline_png"] || ![entry[@"safe_queue"] boolValue]) migrate=YES;
        [entry removeObjectsForKeys:@[@"approved_context",@"safe_baseline_png",@"raw_png",@"media_missing",@"element",@"ocr_text",
            @"source_candidates",@"url",@"document",@"window",@"element_label",@"source_project",@"project"]];
        for (NSString *key in @[@"stored_image",@"stored_baseline"]) {
            if (![entry[key] boolValue]) continue;
            BOOL baseline=[key isEqual:@"stored_baseline"];
            NSString *digestKey=baseline ? @"baseline_digest":@"image_digest";
            NSString *file=arQueueImagePath(entry,baseline);
            [persisted addObject:file.lastPathComponent];
            if (!arPrivateDirectory(file.stringByDeletingLastPathComponent) || !arPrivateFile(file,128*1024*1024)) {
                entry[@"media_missing"]=@YES;
                continue;
            }
            if (!entry[digestKey]) {
                NSString *digest=arImageDigest([NSData dataWithContentsOfFile:file]);
                if (digest) entry[digestKey]=digest;
                migrate=YES;
            }
            if ([entry[digestKey] length]!=64) entry[@"media_missing"]=@YES;
        }
        if (!entry[@"target"]) entry[@"target"]=@"";
        if (![entry[@"safe_queue"] boolValue]) {
            entry[@"minimal"]=@YES;
            entry[@"safe_queue"]=@YES;
        }
        if (entry[@"video_path"] && ![fm isReadableFileAtPath:entry[@"video_path"]])
            entry[@"media_missing"]=@YES;
        [self.queue addObject:entry];
    }
    self.persistedQueueFiles=persisted;
    if (migrate) [self saveQueueToDisk];
    [self updateBadgeTitle];
    [self refreshPermissionMenu];
}

- (void)showQueueRecovery {
    if (!self.queueReadOnly && !self.recoveryDirectory) return;
    NSAlert *notice=[NSAlert new];
    notice.alertStyle=NSAlertStyleWarning;
    notice.messageText=self.queueReadOnly ? L(@"队列无法安全读取",@"Could not read the queue") :
        L(@"已保护损坏的待发队列",@"Damaged queue preserved");
    notice.informativeText=self.queueReadOnly ?
        L(@"没有覆盖原文件。请检查目录权限后重新启动。",@"The original files are intact. Check folder permissions and restart.") :
        L(@"可确认完整的草稿已恢复。原索引和无法归类的截图已单独保留，可能包含私密信息。请核对原对话再决定是否重新批注，处理后可删除恢复目录。",
          @"Intact drafts were recovered. The original index and unmatched screenshots are saved separately and may be private. Check your conversation before resending, then remove the recovery folder.");
    [notice addButtonWithTitle:L(@"知道了",@"OK")];
    [notice addButtonWithTitle:L(@"查看文件",@"Show files")];
    if ([notice runModal]==NSAlertSecondButtonReturn)
        [NSWorkspace.sharedWorkspace selectFile:self.recoveryDirectory ?: queueStorePath() inFileViewerRootedAtPath:@""];
}

// Recovery is read-only until the server confirms a receipt for the entire
// original batch. Never deliver to the current destination during startup.
- (NSArray *)receiptBatches:(NSArray *)items {
    NSMutableDictionary *groups=[NSMutableDictionary dictionary];
    for (NSDictionary *item in items) {
        NSString *key=item[@"request_id"];
        if (!key || item[@"png"] || item[@"safe_baseline_png"]) continue;
        if (!groups[key]) groups[key]=@{@"request_id":key,@"target":item[@"target"] ?: @"",
                                       @"items":[NSMutableArray array]};
        [groups[key][@"items"] addObject:[item copy]];
    }
    return groups.allValues;
}
- (BOOL)applyReceipts:(NSDictionary *)receipts {
    if (self.sending || self.queueReadOnly || !receipts.count) return NO;
    self.queueReceipts=receipts;
    NSMutableArray *accepted=[NSMutableArray array];
    for (NSDictionary *entry in self.queue) {
        if (!entry[@"request_id"] || ![entry[@"target"] length]) continue;
        NSDictionary *receipt=receipts[entry[@"request_id"]];
        if ([receipt[@"matched"] boolValue] && [receipt[@"batch"] length] &&
            ([receipt[@"delivery"] isEqual:@"received"] || [receipt[@"delivery"] isEqual:@"sent"] ||
             [receipt[@"delivery"] isEqual:@"queued"] || [receipt[@"completed"] boolValue]))
            [accepted addObject:entry];
    }
    BOOL removed=accepted.count && [self discardQueueEntries:accepted];
    if (removed) {
        [self updateBadgeTitle];
        [self syncFloatingDock];
    }
    if (self.queueWindow.isVisible) {
        if (self.queue.count) [self redrawQueueWindow];
        else [self.queueWindow orderOut:nil];
    }
    return removed;
}
- (void)recoverQueueReceipts {
    NSArray *batches=[self receiptBatches:self.queue];
    if (!batches.count || self.sending || self.queueReadOnly) return;
    [self performClientAction:@{@"client":@"receipts",@"batches":batches} done:^(NSDictionary *result){
        if ([self applyReceipts:result[@"receipts"]])
            [self showFloatingHudToast:L(@"已恢复投递记录，可在最近发送中查看",
                                         @"Delivery recovered. See History for details.")];
    }];
}
- (void)checkPreviousSubmission:(NSArray *)items {
    NSString *key=items.firstObject[@"request_id"];
    NSString *target=[self currentDestination];
    NSArray *batches=[self receiptBatches:items];
    if (!key || batches.count!=1 || self.sending) return;
    self.sending=YES;
    [self updateBadgeTitle];
    [self performClientAction:@{@"client":@"receipts",@"batches":batches} done:^(NSDictionary *result){
        self.sending=NO;
        [self updateBadgeTitle];
        if (![[self currentDestination] isEqual:target] ||
            ![[self matchingQueue:YES] isEqualToArray:items]) return;
        NSDictionary *receipt=result[@"receipts"][key];
        NSString *status=receipt[@"delivery"];
        if (!status.length || [status isEqual:@"changed"]) {
            alert(L(@"无法核对原批次",@"Could not confirm the batch"),
                result[@"error"] ?: L(@"内容或接收者已变化。请先核对历史记录。",@"Review the original content and recipient in History."));
            return;
        }
        self.queueReceipts=result[@"receipts"];
        if (receipt[@"batch"]) {
            // Re-read an exact receipt. If it disappears between these two
            // calls, do not silently fall through to a new delivery.
            [self dispatchItems:items];
            return;
        }
        NSAlert *confirm=[NSAlert new];
        confirm.messageText=L(@"没有找到上次提交的回执",@"No receipt found");
        confirm.informativeText=[NSString stringWithFormat:
            L(@"请先核对“%@”是否已收到这批批注。若历史已被删除，重试可能重复发送。",
              @"Check whether “%@” already received this batch. Retrying after history was cleared may send it twice."),
            self.label ?: @""];
        [confirm addButtonWithTitle:L(@"取消",@"Cancel")];
        [confirm addButtonWithTitle:target.length ? L(@"确认重试",@"Retry") : L(@"复制批注",@"Copy notes")];
        if ([confirm runModal]==NSAlertSecondButtonReturn && [[self currentDestination] isEqual:target])
            [self dispatchItems:items];
    }];
}

// Only unsubmitted entries can move. Their source hints belong to the original
// project. Drop them, including any cached OCR, before changing the target.
- (BOOL)applyQueueEdit:(NSMutableDictionary *)entry text:(NSString *)text move:(BOOL)move {
    if (self.sending || self.queueReadOnly || entry[@"request_id"] ||
        [self.queue indexOfObjectIdenticalTo:entry]==NSNotFound) return NO;
    NSString *note=arRedactedText([text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet]);
    if ((!note.length && !entry[@"video_path"]) || note.length>4000) return NO;
    NSDictionary *original=[entry copy];
    entry[@"text"]=note;
    if (move && ![entry[@"target"] isEqual:[self currentDestination]]) {
        [entry removeObjectsForKeys:@[@"approved_context",@"element",@"element_label",@"ocr_text",@"source_candidates",
            @"source_project",@"project",@"cursor_hex",@"url",@"document",@"window",@"raw_png"]];
        entry[@"target"]=[self currentDestination];
        entry[@"receiver_label"]=self.label ?: L(@"手动复制",@"Manual copy");
        entry[@"minimal"]=@YES;
    }
    if ([entry isEqual:original]) return YES;
    if (![self saveQueueToDisk]) {
        [entry setDictionary:original];
        return NO;
    }
    self.queueEdited=entry;
    self.queueEditBefore=original;
    return YES;
}
- (void)undoQueueEdit:(id)sender {
    NSMutableDictionary *entry=self.queueEdited;
    if (!entry || !self.queueEditBefore || self.sending || entry[@"request_id"] ||
        [self.queue indexOfObjectIdenticalTo:entry]==NSNotFound) return;
    NSDictionary *current=[entry copy];
    [entry setDictionary:self.queueEditBefore];
    if (![self saveQueueToDisk]) {
        [entry setDictionary:current];
        return;
    }
    self.queueEdited=nil;
    self.queueEditBefore=nil;
    [self redrawQueueWindow];
    [self updateBadgeTitle];
}
- (void)editQueuedNote:(NSButton *)sender {
    if (self.sending || self.busy || sender.tag<0 || sender.tag>=(NSInteger)self.queue.count) return;
    NSMutableDictionary *entry=self.queue[sender.tag];
    BOOL locked=entry[@"request_id"]!=nil;
    NSString *destination=[self currentDestination];
    BOOL canMove=!locked && !entry[@"media_missing"] && ![entry[@"target"] isEqual:destination] && !getenv("AR_MANUAL_ONLY");
    NSAlert *dialog=[NSAlert new];
    dialog.messageText=locked ? L(@"待确认的批注",@"Unconfirmed note") : L(@"编辑待发批注",@"Edit queued note");
    dialog.informativeText=[NSString stringWithFormat:L(@"接收者 · %@",@"Recipient · %@"),
        entry[@"receiver_label"] ?: L(@"手动复制",@"Manual copy")];
    CGFloat w=456, h=canMove ? 360 : 308;
    ARStack *stack=[[ARStack alloc] initWithFrame:NSMakeRect(0,0,w,h)];
    NSString *path=entry[@"video_path"];
    NSRect stage=NSMakeRect(0,0,w,197);
    AVPlayerView *player=nil;
    if (path && arPrivateFile(path,2LL*1024*1024*1024) &&
        [path.stringByDeletingLastPathComponent isEqual:supportDir()] &&
        [[NSUUID alloc] initWithUUIDString:path.lastPathComponent.stringByDeletingPathExtension]) {
        player=[[AVPlayerView alloc] initWithFrame:stage];
        player.controlsStyle=AVPlayerViewControlsStyleInline;
        player.showsSharingServiceButton=NO;
        player.showsFullScreenToggleButton=NO;
        player.player=[AVPlayer playerWithURL:[NSURL fileURLWithPath:path]];
        [stack addSubview:player];
    } else {
        NSData *bytes=entry[@"stored_image"] ? arReadQueueImage(entry,NO) :
            [entry[@"png"] isKindOfClass:NSData.class] ? entry[@"png"] : nil;
        NSImage *image=bytes ? [[NSImage alloc] initWithData:bytes] : nil;
        if (image) {
            NSImageView *view=[NSImageView imageViewWithImage:image];
            view.frame=stage;
            view.imageScaling=NSImageScaleProportionallyUpOrDown;
            view.accessibilityLabel=L(@"待发送的截图",@"Queued screenshot");
            [stack addSubview:view];
        } else {
            caption(stack,L(@"无法读取原附件，未重新发送。",@"Attachment unavailable. Nothing resent."),
                NSMakeRect(0,80,w,28),13,NO).alignment=NSTextAlignmentCenter;
        }
    }
    NSScrollView *scroll=[[NSScrollView alloc] initWithFrame:NSMakeRect(0,207,w,78)];
    scroll.hasVerticalScroller=YES;
    scroll.borderType=NSBezelBorder;
    NSTextView *editor=[[NSTextView alloc] initWithFrame:NSMakeRect(0,0,w-18,74)];
    editor.font=[NSFont systemFontOfSize:13];
    editor.textContainerInset=NSMakeSize(5,5);
    editor.verticallyResizable=YES;
    editor.autoresizingMask=NSViewWidthSizable;
    editor.richText=NO;
    editor.editable=!locked;
    editor.allowsUndo=YES;
    editor.string=entry[@"text"] ?: @"";
    editor.accessibilityLabel=L(@"批注意见",@"Feedback");
    scroll.documentView=editor;
    [stack addSubview:scroll];
    NSButton *move=nil;
    if (canMove) {
        move=[NSButton checkboxWithTitle:[NSString stringWithFormat:L(@"仅将这一条移到 %@",
            @"Move this note only to %@"),self.label ?: L(@"手动复制",@"Manual copy")] target:nil action:nil];
        move.frame=NSMakeRect(0,294,w,22);
        move.toolTip=move.title;
        [stack addSubview:move];
        caption(stack,L(@"移动后不附带原项目的窗口、OCR、元素或源码。",@"Moving removes original window, OCR, element and source hints."),
            NSMakeRect(19,317,w-20,18),11.5,NO);
    } else if (locked) {
        caption(stack,L(@"须先确认原批次，不能单独改写。",@"Check the original receipt before making changes."),
            NSMakeRect(0,291,w,17),11.5,NO);
    }
    dialog.accessoryView=stack;
    [dialog addButtonWithTitle:locked ? L(@"关闭",@"Close") : L(@"取消",@"Cancel")];
    if (!locked) [dialog addButtonWithTitle:L(@"保存修改",@"Save changes")];
    dialog.window.initialFirstResponder=editor;
    while ([dialog runModal]==NSAlertSecondButtonReturn && !locked) {
        if (editor.hasMarkedText) continue;
        if (![[self currentDestination] isEqual:destination]) {
            alert(L(@"接收者已变更",@"Recipient changed"),L(@"请重新打开这条批注。",@"Reopen the queued note."));
            break;
        }
        NSString *text=[editor.string stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if ((!text.length && !path) || text.length>4000) {
            dialog.informativeText=L(@"请填写不超过 4000 字的意见。",@"Enter a note up to 4000 characters.");
            continue;
        }
        if (![arRedactedText(text) isEqual:text]) {
            editor.string=arRedactedText(text);
            dialog.informativeText=L(@"已隐藏疑似密钥，请核对后再保存。",@"Possible credentials hidden. Review the text before saving.");
            continue;
        }
        if ([self applyQueueEdit:entry text:text move:move.state==NSControlStateValueOn]) {
            [self updateBadgeTitle];
            [self redrawQueueWindow];
        }
        break;
    }
    [player.player pause];
    player.player=nil;
}
