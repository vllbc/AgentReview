// Private PDFKit worker for the standalone app. Input comes from stdin. No
// document is opened in a viewer, and annotations and actions are never run.
#import <PDFKit/PDFKit.h>
#import <ImageIO/ImageIO.h>

static NSDictionary *readLine(PDFSelection *line, PDFPage *page, CGRect crop,
                              CGAffineTransform transform, CGSize size) {
    NSString *text=[line.string stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (!text.length) return nil;
    if (text.length>300) text=[text substringWithRange:[text rangeOfComposedCharacterSequencesForRange:NSMakeRange(0,300)]];
    CGRect box=CGRectIntersection(crop,[line boundsForPage:page]);
    if (CGRectIsEmpty(box)) return nil;
    CGRect pixels=CGRectApplyAffineTransform(box,transform);
    return @{@"text":text,@"box":@[@(CGRectGetMinX(pixels)/size.width),
          @(1-CGRectGetMaxY(pixels)/size.height),@(pixels.size.width/size.width),
          @(pixels.size.height/size.height)]};
}

static BOOL renderPage(CGPDFPageRef source,CGAffineTransform transform,CGSize size,NSUInteger number) {
    CGColorSpaceRef space=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef context=CGBitmapContextCreate(NULL,size.width,size.height,8,0,space,kCGImageAlphaNoneSkipLast);
    CGColorSpaceRelease(space);
    if (!context) return NO;
    CGContextSetRGBFillColor(context,1,1,1,1);
    CGContextFillRect(context,(CGRect){CGPointZero,size});
    CGContextConcatCTM(context,transform);
    CGContextDrawPDFPage(context,source);
    CGImageRef image=CGBitmapContextCreateImage(context);
    CGContextRelease(context);
    if (!image) return NO;
    NSMutableData *bytes=[NSMutableData data];
    CGImageDestinationRef output=CGImageDestinationCreateWithData((__bridge CFMutableDataRef)bytes,CFSTR("public.png"),1,NULL);
    BOOL saved=NO;
    if (output) {
        CGImageDestinationAddImage(output,image,NULL);
        if (CGImageDestinationFinalize(output)) {
            NSString *file=[NSString stringWithFormat:@"%lu.png",(unsigned long)number];
            saved=[bytes writeToFile:file options:NSDataWritingWithoutOverwriting error:NULL];
        }
        CFRelease(output);
    }
    CGImageRelease(image);
    return saved;
}

int main(int argc,const char **argv) {
    @autoreleasepool {
        BOOL render=argc==2 && !strcmp(argv[1],"--render");
        NSData *bytes=NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
        PDFDocument *doc=[[PDFDocument alloc] initWithData:bytes];
        if (!doc || [doc isLocked] || !doc.pageCount || doc.pageCount>(render ? 100 : 200)) return 2;
        NSMutableArray *pages=[NSMutableArray array];
        for (NSUInteger i=0;i<doc.pageCount;i++) @autoreleasepool {
            PDFPage *page=[doc pageAtIndex:i];
            CGPDFPageRef source=page.pageRef;
            if (!source) return 3;
            CGRect crop=CGRectIntersection(CGPDFPageGetBoxRect(source,kCGPDFCropBox),
                                           CGPDFPageGetBoxRect(source,kCGPDFMediaBox));
            if (CGRectIsEmpty(crop) || !isfinite(crop.size.width) || !isfinite(crop.size.height)) return 3;
            BOOL swap=abs(CGPDFPageGetRotationAngle(source)%180)==90;
            CGFloat side=MAX(crop.size.width,crop.size.height);
            CGSize natural=swap ? CGSizeMake(crop.size.height,crop.size.width) : crop.size;
            CGSize size=CGSizeMake(MAX(1,round(1800*(natural.width/side))),MAX(1,round(1800*(natural.height/side))));
            // Core Graphics fits down, never up. Scale the natural coordinates
            // explicitly so small pages fill the canvas too.
            CGAffineTransform pageTF=CGPDFPageGetDrawingTransform(source,kCGPDFCropBox,(CGRect){CGPointZero,natural},0,true);
            CGAffineTransform tf=CGAffineTransformConcat(pageTF,CGAffineTransformMakeScale(
                size.width/natural.width,size.height/natural.height));
            if (render && !renderPage(source,tf,size,i+1)) return 4;
            NSMutableArray *lines=[NSMutableArray array];
            if (doc.allowsCopying && page.numberOfCharacters) {
                PDFSelection *all=[page selectionForRange:NSMakeRange(0,MIN(65000,page.numberOfCharacters))];
                for (PDFSelection *line in all.selectionsByLine) {
                    NSDictionary *item=readLine(line,page,crop,tf,size);
                    if (item) [lines addObject:item];
                    if (lines.count>=400) break;
                }
            }
            [pages addObject:lines];
        }
        NSData *json=[NSJSONSerialization dataWithJSONObject:pages options:0 error:NULL];
        if (!json) return 5;
        fwrite(json.bytes,1,json.length,stdout);
    }
}
