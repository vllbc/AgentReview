// Offline. Only reads generated page images, never a screen or a live AX tree.
#define main desktopMain
#import "Desktop.m"
#undef main

static double milliseconds(CFTimeInterval start) { return (CACurrentMediaTime()-start)*1000; }
static NSDictionary *recognize(NSString *path,NSDictionary *scene,int runs) {
    NSData *data=[NSData dataWithContentsOfFile:path];
    CGImageSourceRef source=CGImageSourceCreateWithData((__bridge CFDataRef)data,NULL);
    if (!source) exit(10);
    CGImageRef cg=CGImageSourceCreateImageAtIndex(source,0,NULL);
    CFRelease(source);
    if (!cg) exit(11);
    double scale=[scene[@"scale"] doubleValue];
    NSRect frame=NSMakeRect(0,0,CGImageGetWidth(cg)/scale,CGImageGetHeight(cg)/scale);
    NSMutableArray *times=[NSMutableArray array], *hitTimes=[NSMutableArray array];
    NSArray *nodes=nil;
    for (int n=-1;n<runs;n++) @autoreleasepool {
        CFTimeInterval start=CACurrentMediaTime();
        nodes=arBuildVisualElements(cg,frame,NSHeight(frame),frame,YES);
        if (n>=0) [times addObject:@(milliseconds(start))];
    }
    CGImageRelease(cg);
    NSMutableArray *results=[NSMutableArray array];
    for (NSDictionary *target in scene[@"targets"]) @autoreleasepool {
        NSArray *point=target[@"point"];
        NSPoint p=NSMakePoint([point[0] doubleValue],[point[1] doubleValue]);
        NSArray *chain=nil;
        for (int n=0;n<runs*20;n++) {
            CFTimeInterval start=CACurrentMediaTime();
            chain=arLiveCandidates(nil,nodes,p,frame,YES);
            [hitTimes addObject:@(milliseconds(start)*1000)];
        }
        NSMutableArray *boxes=[NSMutableArray array];
        for (NSDictionary *node in chain) {
            [boxes addObject:@{@"box": arRectValues([node[@"rect"] rectValue]),
                               @"role": node[@"meta"][@"role"] ?: @"unknown"}];
        }
        [results addObject:boxes];
    }
    return @{@"scan_ms":times,@"pick_us":hitTimes,@"nodes":@(nodes.count),@"hits":results};
}

int main(int argc,char **argv) {
    @autoreleasepool {
        if (argc!=3 || !getenv("AGENTREVIEW_HOME") || getenv("T3CODE_THREAD_ID")) return 2;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        NSString *manifest=@(argv[1]);
        NSDictionary *scenes=[NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfFile:manifest] options:0 error:nil];
        int runs=atoi(argv[2]);
        if (!scenes.count || runs<1 || runs>100) return 3;
        NSMutableDictionary *report=[NSMutableDictionary dictionary];
        for (NSString *name in [scenes.allKeys sortedArrayUsingSelector:@selector(compare:)]) @autoreleasepool {
            NSString *path=[manifest.stringByDeletingLastPathComponent stringByAppendingPathComponent:name];
            report[name]=recognize(path,scenes[name],runs);
        }
        NSData *json=[NSJSONSerialization dataWithJSONObject:report options:0 error:nil];
        [[NSFileHandle fileHandleWithStandardOutput] writeData:json];
    }
}
