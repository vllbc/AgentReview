// Isolated settings flow using the native window and synthetic session metadata.
#define main desktopMain
#import "../agentreview/Desktop.m"
#undef main

@interface DemoClient : Desk
@end
@implementation DemoClient
- (NSDictionary *)bridge:(NSDictionary *)info {
    if ([info[@"client"] isEqual:@"catalog"])
        return @{
            @"active" : @"codex",
            @"session" : @"abc00112",
            @"agents" : @[
                @{@"id" : @"t3", @"name" : @"T3 Code", @"mode" : @"原对话"},
                @{@"id" : @"codex", @"name" : @"Codex", @"mode" : @"入队或续接"},
                @{@"id" : @"claude", @"name" : @"Claude Code", @"mode" : @"终端续接"},
                @{@"id" : @"agy", @"name" : @"Antigravity", @"mode" : @"终端续接"},
                @{@"id" : @"pi", @"name" : @"Pi", @"mode" : @"终端续接"},
                @{@"id" : @"manual", @"name" : @"手动复制", @"mode" : @"Zed、Gemini"}
            ]
        };
    if ([info[@"client"] isEqual:@"sessions"])
        return @{
            @"sessions" : @[
                @{
                    @"id" : @"abc00112",
                    @"title" : @"优化工作台的数据面板",
                    @"project" : @"/Projects/atlas"
                },
                @{
                    @"id" : @"fce23809",
                    @"title" : @"AgentReview 客户端设计",
                    @"project" : @"/Projects/agentreview"
                },
                @{
                    @"id" : @"c9f56d81",
                    @"title" : @"Refine onboarding and keyboard shortcuts",
                    @"project" : @"/Projects/studio"
                },
                @{
                    @"id" : @"a3f96c08",
                    @"title" : @"调整年度报告的字体与图表间距",
                    @"project" : @"/Projects/atlas"
                }
            ]
        };
    if ([info[@"agent"] isEqual:@"t3"] && [info[@"session"] isEqual:@"hosted"])
        return @{@"target" : @"hosted", @"label" : @"T3 · hosted"};
    if ([info[@"client"] isEqual:@"bind"] && [info[@"session"] isEqual:@"fce23809"])
        return @{@"target" : @"test", @"label" : @"Codex · e23809"};
    exit(41);
}
@end
static void snapshot(NSView *v, NSString *name) {
    if (!getenv("AR_TEST_SHOTS"))
        return;
    [v displayIfNeeded];
    NSBitmapImageRep *rep = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
    [v cacheDisplayInRect:v.bounds toBitmapImageRep:rep];
    [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
        writeToFile:[NSString stringWithFormat:@"%s/%@.png", getenv("AR_TEST_SHOTS"), name]
         atomically:YES];
}
int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        DemoClient *desk = [DemoClient new];
        desk.label = @"Codex · c00112";
        dispatch_async(dispatch_get_main_queue(), ^{
          [desk showClient:nil];
          dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            if (desk.sessions.count != 4)
                exit(42);
            ARRow *r = desk.conversations.documentView.subviews[1];
            [r performClick:nil];
            if (!desk.connect.enabled)
                exit(43);
            snapshot(desk.client.contentView, @"sessions");
            desk.search.stringValue = @"agentreview";
            [desk controlTextDidChange:[NSNotification
                                           notificationWithName:NSControlTextDidChangeNotification
                                                         object:desk.search]];
            if (desk.connect.enabled || desk.conversations.documentView.subviews.count != 1)
                exit(44);
            [desk.conversations.documentView.subviews.firstObject performClick:nil];
            [desk.connect performClick:nil];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
              if (![desk.target isEqual:@"test"])
                  exit(45);
              [desk general:nil];
              snapshot(desk.client.contentView, @"general");
              [desk displayAgent:desk.agentRows[3]];
              desk.loadID++;
              desk.sessions = @[ @{
                  @"id" : @"hosted",
                  @"source" : @"t3",
                  @"provider" : @"antigravity_2",
                  @"title" : @"Example",
                  @"project" : @"/tmp",
                  @"settled" : @YES
              } ];
              [desk drawSessions];
              [desk.conversations.documentView.subviews.firstObject performClick:nil];
              [desk.connect performClick:nil];
              dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(),
                             ^{
                               if (![desk.target isEqual:@"hosted"] || ![desk.activeAgent isEqual:@"t3"])
                                   exit(46);
                               [desk.client close];
                               NSLog(@"Native client search, selection, binding and settings OK");
                               exit(0);
                             });
            });
          });
        });
        [NSApp run];
    }
    return 1;
}
