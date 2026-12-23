// Standalone test harness, never launches the app or captures a user's screen.
#define main desktopMain
#import "../agentreview/Desktop.m"
#undef main
#import <sys/resource.h>

static long peakMemory(void) {
    struct rusage r;
    return getrusage(RUSAGE_SELF,&r)==0 ? r.ru_maxrss : -1;
}
static double milliseconds(CFTimeInterval start) {
    return (CACurrentMediaTime()-start)*1000.0;
}
int main(int argc,char **argv) {
    @autoreleasepool {
        if (argc!=3 || !getenv("AR_BENCH") || !getenv("AGENTREVIEW_HOME") || getenv("T3CODE_THREAD_ID")) return 2;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        int count=atoi(argv[1]);
        Desk *desk=[Desk new];
        desk.queue=[NSMutableArray array];
        desk.target=@"";
        desk.pythonPath=@(getenv("AR_PYTHON"));
        NSImage *image=[[NSImage alloc] initWithContentsOfFile:@(argv[2])];
        if (!image) return 3;
        NSMutableArray *save=[NSMutableArray array],*enqueue=[NSMutableArray array];
        long imageBytes=0;
        NSString *mode=NSProcessInfo.processInfo.environment[@"AR_MODE"] ?: @"balanced";
        @autoreleasepool { if (!pngForAIImage(image,mode,NULL)) return 4; }
        long warm=peakMemory();
        for (int i=0;i<count;i++) @autoreleasepool {
            CFTimeInterval begin=CACurrentMediaTime();
            NSSize pixels;
            NSData *encoded=pngForAIImage(image,mode,&pixels);
            if (pixels.width!=2880 || pixels.height!=1800) return 5;
            imageBytes+=encoded.length;
            NSMutableDictionary *entry=[@{@"target":@"", @"safe_queue":@YES,@"minimal":@YES,
                @"text":[NSString stringWithFormat:@"合成界面，检查第 %d 项", i+1],
                @"orig_size":@[@2880,@1800],@"png":encoded} mutableCopy];
            CFTimeInterval start=CACurrentMediaTime();
            [desk.queue addObject:entry];
            if (![desk saveQueueToDisk]) return 6;
            [save addObject:@(milliseconds(start))];
            [enqueue addObject:@(milliseconds(begin))];
        }
        long saved=peakMemory();
        [desk.queue removeAllObjects];
        CFTimeInterval restore=CACurrentMediaTime();
        @autoreleasepool { [desk loadQueueFromDisk]; }
        double restoreMs=milliseconds(restore);
        long restored=peakMemory();
        if (desk.queue.count!=count) return 7;
        NSArray *batch=[desk matchingQueue:NO];
        NSString *rid=NSUUID.UUID.UUIDString;
        for (NSMutableDictionary *entry in batch) entry[@"request_id"]=rid;
        if (![desk saveQueueToDisk]) return 8;
        NSDictionary *request=@{@"target":@"",@"items":batch,@"request_id":rid};
        CFTimeInterval send=CACurrentMediaTime();
        NSDictionary *reply=[desk bridge:request];
        double submitMs=milliseconds(send);
        if (!reply[@"id"] || [reply[@"count"] intValue]!=count) {
            NSLog(@"Submission failed: %@",reply[@"error"]); return 9;
        }
        long submitted=peakMemory();
        CFTimeInterval replay=CACurrentMediaTime();
        NSDictionary *second=[desk bridge:request];
        double replayMs=milliseconds(replay);
        if (![second[@"recovered"] boolValue] || ![second[@"id"] isEqual:reply[@"id"]]) return 10;
        CFTimeInterval history=CACurrentMediaTime();
        NSDictionary *view=[desk bridge:@{@"client":@"history"}];
        double historyMs=milliseconds(history);
        if ([view[@"items"] count]!=1 || [[view[@"items"] firstObject][@"entries"] count]!=count) return 11;
        NSUInteger wire=[NSJSONSerialization dataWithJSONObject:request options:0 error:nil].length;
        NSUInteger index=[NSData dataWithContentsOfFile:queueStorePath()].length;
        if (![desk discardQueueEntries:batch]) return 12;
        NSDictionary *result=@{@"items":@(count),@"png_bytes":@(imageBytes),@"index_bytes":@(index),
             @"rpc_bytes":@(wire),@"enqueue_ms":enqueue,@"save_ms":save,@"restore_ms":@(restoreMs),
             @"submit_ms":@(submitMs),@"retry_ms":@(replayMs),@"history_ms":@(historyMs),
             @"warm_rss":@(warm),@"saved_rss":@(saved),@"restore_rss":@(restored),
             @"submit_rss":@(submitted),@"peak_rss":@(peakMemory())};
        NSData *json=[NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
        [[NSFileHandle fileHandleWithStandardOutput] writeData:json];
    }
}
