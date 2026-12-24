// Find discrete fills that do not have an accessible element or a rectangular
// outline (chart bars, SVG nodes, table cells). Nothing here leaves memory.
#pragma once

typedef struct {
    int left, right, top, bottom, pixels, parent;
    uint32_t color;
} ARFill;
typedef struct { int start, end, index; } ARSpan;

static inline BOOL arNearColor(uint32_t a, uint32_t b, int tol) {
    if (a==b) return YES;
    unsigned span=(unsigned)(tol*2);
    return (unsigned)((int)(a&255)-(int)(b&255)+tol)<=span &&
           (unsigned)((int)((a>>8)&255)-(int)((b>>8)&255)+tol)<=span &&
           (unsigned)((int)((a>>16)&255)-(int)((b>>16)&255)+tol)<=span;
}

static int arFillRoot(ARFill *fills, int i) {
    while (fills[i].parent!=i) {
        fills[i].parent=fills[fills[i].parent].parent;
        i=fills[i].parent;
    }
    return i;
}

static void arJoinFill(ARFill *fills,int a,int b) {
    if (a==b) return;
    ARFill *dst=fills+a,*src=fills+b;
    dst->left=MIN(dst->left,src->left);
    dst->right=MAX(dst->right,src->right);
    dst->top=MIN(dst->top,src->top);
    dst->bottom=MAX(dst->bottom,src->bottom);
    dst->pixels+=src->pixels;
    src->parent=a;
}

// Runs are half-open. A single forward sweep over the preceding row links
// touching spans. Bound work on photos/noise instead of accumulating tiny blobs.
static int arFindFills(const uint32_t *pixels,int width,int height,ARFill *fills,int capacity) {
    ARSpan *rows=calloc(2*width,sizeof(ARSpan));
    if (!rows) return 0;
    int lastCount=0,total=0;
    for (int y=0;y<height;y++) {
        ARSpan *curr=rows+(y&1)*width;
        ARSpan *prev=rows+(!(y&1))*width;
        int count=0,j=0;
        const uint32_t *line=pixels+y*width;
        for (int x=0;x<width;) {
            int start=x++;
            uint32_t color=line[start];
            while (x<width && arNearColor(line[x],line[x-1],5)) x++;
            if (x-start<4) continue;
            while (j<lastCount && prev[j].end<=start) j++;
            int id=-1;
            for (int k=j;k<lastCount && prev[k].start<x;k++) {
                int p=arFillRoot(fills,prev[k].index);
                int mid=(MAX(start,prev[k].start)+MIN(x,prev[k].end))/2;
                if (!arNearColor(line[mid],(line-width)[mid],5)) continue;
                if (id<0) id=p;
                else arJoinFill(fills,id,p);
            }
            if (id<0) {
                if (total>=capacity) { free(rows); return 0; }
                id=total++;
                fills[id]=(ARFill){start,x,y,y+1,0,id,color};
            }
            ARFill *f=fills+id;
            f->pixels+=x-start;
            f->left=MIN(f->left,start);
            f->right=MAX(f->right,x);
            f->bottom=y+1;
            curr[count++]=(ARSpan){start,x,id};
        }
        lastCount=count;
    }
    free(rows);
    return total;
}

static void arAddFill(NSMutableArray *nodes,NSRect rect,NSString *role,NSString *name) {
    [nodes addObject:@{@"rect":[NSValue valueWithRect:rect],@"is_visual":@YES,
                       @"label":name,@"meta":@{@"role":role}}];
}

// Short labels (especially CJK) can be below the OCR confidence threshold.
// Only take the bounds of ink inside a coherent flat field. Do not guess text.
static NSRect arInkInside(const ARFill *f,const uint32_t *pixels,int width) {
    int l=f->right,t=f->bottom,r=0,b=0,count=0,columns=0;
    for (int x=f->left+3;x<f->right-3;x++) {
        BOOL ink=NO;
        for (int y=f->top+3;y<f->bottom-3;y++) {
            if (arNearColor(pixels[y*width+x],f->color,45)) continue;
            t=MIN(t,y); b=MAX(b,y+1);
            ink=YES; count++;
        }
        if (ink) { columns++; l=MIN(l,x); r=x+1; }
    }
    if (b-t<7 || r-l<10 || b-t>48 || count<15 || count>.68*(r-l)*(b-t) ||
        columns<.43*(r-l) || r-l<1.15*(b-t)) return NSZeroRect;
    return NSMakeRect(l-3,t-2,r-l+6,b-t+4);
}


// A tiny square control immediately before/after a label can share the same
// horizontal run of ink. Require a solid perimeter, contrast on both sides
// and an interior glyph. This avoids splitting a word at a vertical stroke.
static NSRect arEndMarker(const uint32_t *pixels,int width,int height,ARFill g,BOOL right) {
    int h=g.bottom-g.top, y=(g.top+g.bottom)/2;
    if (h<6 || h>32 || g.right-g.left<24) return NSZeroRect;
    int side=right ? -1 : 1;
    for (int delta=0;delta<4;delta++) {
        int x=(right ? g.right-1 : g.left)+side*delta;
        if (x<1 || x>=width-1) continue;
        uint32_t c=pixels[y*width+x];
        if (arNearColor(c,pixels[y*width+x-side],55)) continue;
        int t=y,b=y+1;
        while (t>0 && y-t<31 && arNearColor(c,pixels[(t-1)*width+x],32)) t--;
        while (b<height && b-y<31 && arNearColor(c,pixels[b*width+x],32)) b++;
        int size=b-t;
        if (size<10 || size>32 || size<h*.6 || size>h*1.9) continue;
        int w=1;
        while (w<size+4 && x+w*side>=0 && x+w*side<width &&
               arNearColor(c,pixels[(t+1)*width+x+w*side],32)) w++;
        if (abs(size-w)>2) continue;
        int l=MIN(x,x+(w-1)*side), r=l+w;
        if (l<1 || r>=width || arNearColor(c,pixels[y*width+x+w*side],45)) continue;
        int edge=0,ink=0;
        for (int j=t;j<b;j++) for (int i=l;i<r;i++) {
            if (arNearColor(c,pixels[j*width+i],42)) continue;
            if (i==l || i==r-1 || j==t || j==b-1) edge++;
            else ink++;
        }
        if (edge<=size*.55 && ink>=4 && ink<w*size*.43) return NSMakeRect(l,t,w,size);
    }
    return NSZeroRect;
}

// A short Chinese heading, a small tick label or a mixed-script line can be
// skipped or split by Vision. Find rows of repeated ink transitions, independent
// of language, in the same bounded bitmap we already use for shape detection.
static NSArray *arTextBands(const uint32_t *pixels, int width, int height, NSRect viewport,NSMutableArray *nodes) {
    const int cap=18000;
    ARFill *groups=malloc(sizeof(ARFill)*cap);
    ARSpan *rows=calloc(2*width,sizeof(ARSpan));
    if (!groups || !rows) { free(groups); free(rows); return @[]; }
    int used=0,prevCount=0;
    for (int y=0;y<height;y++) {
        const uint32_t *line=pixels+y*width;
        ARSpan *current=rows+(y&1)*width, *prev=rows+(!(y&1))*width;
        int count=0,j=0;
        for (int x=1;x<width;) {
            while (x<width && arNearColor(line[x-1],line[x],42)) x++;
            if (x>=width) break;
            int start=x,last=x++,edges=1;
            while (x<width && x-last<=10) {
                if (!arNearColor(line[x-1],line[x],42)) { last=x; edges++; }
                x++;
            }
            // A single stem between rows is often a pinned-column divider or
            // a caret. It must not join every label touching that vertical line.
            if (edges<2) continue;
            if (edges==2 && last-start<=2 && y>=12 && y+12<height &&
                !arNearColor(line[start-12*width-1],line[start-12*width],42) &&
                !arNearColor(line[start+12*width-1],line[start+12*width],42)) continue;
            while (j<prevCount && prev[j].end<start-2) j++;
            int id=-1;
            for (int k=j;k<prevCount && prev[k].start<=last+2;k++) {
                int p=arFillRoot(groups,prev[k].index);
                if (id<0) id=p;
                else arJoinFill(groups,id,p);
            }
            if (id<0) {
                if (used>=cap) { free(groups); free(rows); return @[]; }
                id=used++;
                groups[id]=(ARFill){start,last,y,y+1,0,id,0};
            }
            ARFill *g=groups+id;
            g->left=MIN(g->left,start); g->right=MAX(g->right,last);
            g->pixels+=edges; g->bottom=y+1;
            current[count++]=(ARSpan){start,last,id};
        }
        prevCount=count;
    }
    free(rows);
    CGFloat sx=NSWidth(viewport)/width,sy=NSHeight(viewport)/height;
    NSMutableArray *boxes=[NSMutableArray array];
    for (int i=0;i<used && boxes.count<1000;i++) {
        ARFill g=groups[i];
        int w=g.right-g.left,h=g.bottom-g.top;
        if (g.parent!=i || h<6 || h>52 || w<10 || w<h*1.15 || g.pixels<26 ||
            g.pixels<.105*w*h || g.pixels>.77*w*h) continue;
        for (int side=0;side<2;side++) {
            NSRect marker=arEndMarker(pixels,width,height,g,side);
            if (NSIsEmptyRect(marker)) continue;
            NSRect mr=NSMakeRect(NSMinX(viewport)+NSMinX(marker)*sx,NSMinY(viewport)+NSMinY(marker)*sy,
                                  NSWidth(marker)*sx,NSHeight(marker)*sy);
            arAddFill(nodes,mr,@"VisualMarker",L(@"图标",@"Icon"));
        }
        NSRect box=NSMakeRect(NSMinX(viewport)+g.left*sx,NSMinY(viewport)+g.top*sy,w*sx,h*sy);
        [boxes addObject:[NSValue valueWithRect:box]];
    }
    free(groups);
    return boxes;
}

static NSArray *arVisualRegions(CGImageRef image,NSRect viewport,NSArray **bands) {
    if (!image || NSWidth(viewport)<20 || NSHeight(viewport)<20) return @[];
    const int maxFills=24000;
    double ratio=MIN(1.,MIN(2048./NSWidth(viewport),1536./NSHeight(viewport)));
    int width=(int)round(NSWidth(viewport)*ratio);
    int height=(int)round(NSHeight(viewport)*ratio);
    if (width<16 || height<16) return @[];
    uint32_t *pixels=malloc((size_t)width*(size_t)height*sizeof(uint32_t));
    ARFill *fills=malloc(maxFills*sizeof(ARFill));
    if (!pixels || !fills) { free(fills); free(pixels); return @[]; }
    CGColorSpaceRef cs=CGColorSpaceCreateDeviceRGB();
    CGContextRef ctx=CGBitmapContextCreate(pixels,width,height,8,4*width,cs,
        kCGBitmapByteOrder32Little | kCGImageAlphaPremultipliedFirst);
    CGColorSpaceRelease(cs);
    if (!ctx) { free(fills); free(pixels); return @[]; }
    CGContextSetBlendMode(ctx,kCGBlendModeCopy);
    CGContextSetInterpolationQuality(ctx,kCGInterpolationLow);
    CGContextDrawImage(ctx,CGRectMake(0,0,width,height),image);
    CGContextRelease(ctx);
    const CGFloat sx=NSWidth(viewport)/width,sy=NSHeight(viewport)/height;
    NSMutableArray *nodes=[NSMutableArray array];
    __block NSArray *localBands=nil;
    __block int total=0;
    dispatch_apply(2, DISPATCH_APPLY_AUTO, ^(size_t pass) {
        if (pass==0) {
            @autoreleasepool {
                localBands=arTextBands(pixels,width,height,viewport,nodes);
            }
        } else {
            total=arFindFills(pixels,width,height,fills,maxFills);
        }
    });
    *bands=localBands;
    for (int i=0;i<total && nodes.count<600;i++) {
        const ARFill *f=fills+i;
        int w=f->right-f->left,h=f->bottom-f->top;
        if (f->parent!=i || w<11 || h<11 || f->pixels<90 ||
            w*h>.74*width*height || w>26*h || h>26*w ||
            f->left==0 || f->right==width || f->top==0 || f->bottom==height) continue;
        double density=(double)f->pixels/(w*h);
        if (density<.39 || (density<.65 && (w>2*h || h>2*w))) continue;
        // Real fills contrast with the surrounding surface on multiple sides.
        // Suppress minor shading bands and texture islands inside photographs.
        int mx=(f->left+f->right)/2, my=(f->top+f->bottom)/2;
        int contrast=0;
        int around[]={my*width+MAX(0,f->left-2),my*width+MIN(width-1,f->right+1),
                     MAX(0,f->top-2)*width+mx,MIN(height-1,f->bottom+1)*width+mx};
        int near[]={my*width+f->left-1,my*width+f->right,(f->top-1)*width+mx,f->bottom*width+mx};
        for (int k=0;k<4;k++)
            if (!arNearColor(pixels[around[k]],f->color,14) || !arNearColor(pixels[near[k]],f->color,14)) contrast++;
        if (contrast<2) continue;
        NSRect r=NSMakeRect(NSMinX(viewport)+f->left*sx,NSMinY(viewport)+f->top*sy,w*sx,h*sy);
        arAddFill(nodes,r,@"VisualRegion",L(@"图形区域",@"Graphic"));
        if (density>.70 && w>=32 && h>=16 && h<=96 && w<700 && f->pixels<w*h-14) {
            NSRect ink=arInkInside(f,pixels,width);
            if (!NSIsEmptyRect(ink)) {
                NSRect box=NSMakeRect(NSMinX(viewport)+NSMinX(ink)*sx,NSMinY(viewport)+NSMinY(ink)*sy,
                                      NSWidth(ink)*sx,NSHeight(ink)*sy);
                arAddFill(nodes,box,@"VisualLabel",L(@"文字区域",@"Label"));
            }
        }
    }
    free(fills);
    free(pixels);
    return nodes;
}

// Vision occasionally finds high-confidence rectangles in random grain. Use a
// coarse map of irregular two-dimensional edges, not the image's overall color.
enum { ARTextureColumns=16, ARTextureRows=12 };
typedef struct {
    unsigned char grain[ARTextureRows][ARTextureColumns];
    int count;
} ARTextureGrid;

static ARTextureGrid arTextureGrid(CGImageRef image) {
    ARTextureGrid grid={0};
    enum { side=10, width=side*ARTextureColumns, height=side*ARTextureRows };
    if (CGImageGetWidth(image)<width || CGImageGetHeight(image)<height) return grid;
    uint8_t gray[width*height];
    CGColorSpaceRef cs=CGColorSpaceCreateDeviceGray();
    CGContextRef ctx=CGBitmapContextCreate(gray,width,height,8,width,cs,kCGImageAlphaNone);
    CGColorSpaceRelease(cs);
    if (!ctx) return grid;
    CGContextSetInterpolationQuality(ctx,kCGInterpolationNone);
    CGContextSetBlendMode(ctx,kCGBlendModeCopy);
    CGContextDrawImage(ctx,CGRectMake(0,0,width,height),image);
    CGContextRelease(ctx);
    for (int row=0;row<ARTextureRows;row++) {
        for (int col=0;col<ARTextureColumns;col++) {
            int edges=0;
            unsigned shades=0;
            for (int y=1;y<side;y++) {
                const uint8_t *line=gray+(row*side+y)*width+col*side;
                for (int x=1;x<side;x++) {
                    int value=line[x];
                    shades|=1u<<(value>>4);
                    if (abs(value-line[x-1])>32 && abs(value-line[x-width])>32) edges++;
                }
            }
            if (edges>=33 && __builtin_popcount(shades)>=11) {
                grid.grain[row][col]=1;
                grid.count++;
            }
        }
    }
    return grid;
}

static BOOL arTextureInterior(const ARTextureGrid *grid,CGRect bb) {
    if (grid->count<4 || bb.size.width>.22 || bb.size.height>.28) return NO;
    int centerX=(int)(CGRectGetMidX(bb)*ARTextureColumns);
    int centerY=(int)((1-CGRectGetMidY(bb))*ARTextureRows);
    int cells=0, noisy=0;
    for (int y=MAX(0,centerY-1);y<=MIN(ARTextureRows-1,centerY+1);y++)
        for (int x=MAX(0,centerX-1);x<=MIN(ARTextureColumns-1,centerX+1);x++) {
            noisy+=grid->grain[y][x];
            cells++;
        }
    return cells && noisy*4>=cells*3;
}

static CGImageRef arVisionInput(CGImageRef original,const ARTextureGrid *grid) {
    size_t w=CGImageGetWidth(original), h=CGImageGetHeight(original);
    // A noise-heavy retina image can cost 100+ ms in the text detector.
    // Keep the original for actual crops and for the line/fill scanner.
    if (grid->count<ARTextureColumns*ARTextureRows/5 || MAX(w,h)<=1152)
        return CGImageRetain(original);
    double scale=1152.0/MAX(w,h);
    size_t width=MAX(1,lround(w*scale)),height=MAX(1,lround(h*scale));
    CGColorSpaceRef cs=CGColorSpaceCreateDeviceRGB();
    CGContextRef ctx=CGBitmapContextCreate(NULL,width,height,8,width*4,cs,
        kCGBitmapByteOrder32Little | kCGImageAlphaPremultipliedFirst);
    CGColorSpaceRelease(cs);
    if (!ctx) return CGImageRetain(original);
    CGContextSetInterpolationQuality(ctx,kCGInterpolationLow);
    CGContextDrawImage(ctx,CGRectMake(0,0,width,height),original);
    CGImageRef small=CGBitmapContextCreateImage(ctx);
    CGContextRelease(ctx);
    return small ?: CGImageRetain(original);
}

// Combine adjacent type runs before ranking them. A font change should
// not split a sentence, and a Vision box spanning a gutter is not one line.
typedef struct { NSRect box; BOOL vision; } ARTextRun;
static BOOL arAlignedText(NSRect a,NSRect b) {
    CGFloat h=MIN(NSHeight(a),NSHeight(b));
    CGFloat overlap=MIN(NSMaxY(a),NSMaxY(b))-MAX(NSMinY(a),NSMinY(b));
    return overlap>=.62*h && fabs(NSMidY(a)-NSMidY(b))<.35*MAX(NSHeight(a),NSHeight(b));
}

static NSArray *arReconcileText(NSArray *vision,NSArray *bands) {
    NSUInteger capacity=MIN(1000,bands.count)+MIN(1000,vision.count);
    if (!capacity || !bands.count) return vision;
    ARTextRun *runs=calloc(capacity,sizeof(ARTextRun));
    if (!runs) return vision;
    NSUInteger n=0;
    for (NSValue *val in bands) {
        if (n==capacity) break;
        NSRect box=NSInsetRect(val.rectValue,-3,-3);
        for (NSUInteger j=0;j<n;) {
            NSRect prev=runs[j].box;
            CGFloat gap=MAX(NSMinX(box),NSMinX(prev))-MIN(NSMaxX(box),NSMaxX(prev));
            if (gap>.74*MIN(NSHeight(box),NSHeight(prev)) || !arAlignedText(box,prev)) { j++; continue; }
            box=NSUnionRect(box,prev);
            runs[j]=runs[--n];
        }
        runs[n++]=(ARTextRun){box,NO};
    }
    NSUInteger firstVision=n;
    for (NSDictionary *node in vision) {
        if (n==capacity) break;
        NSRect box=[node[@"rect"] rectValue];
        for (NSUInteger j=firstVision;j<n;) {
            NSRect prev=runs[j].box;
            CGFloat gap=MAX(NSMinX(box),NSMinX(prev))-MIN(NSMaxX(box),NSMaxX(prev));
            CGFloat height=MIN(NSHeight(box),NSHeight(prev));
            CGFloat shorter=MIN(NSWidth(box),NSWidth(prev));
            // Wider runs with a sub-em gap often straddle a font change.
            // Short expressions and labels need their own stop across a gutter.
            if (gap>height || !arAlignedText(box,prev)) { j++; continue; }
            if (gap>.55*height) {
                BOOL connected=NO;
                if (shorter>=4*height) for (NSUInteger k=0;k<firstVision;k++) {
                    NSRect band=runs[k].box;
                    if (NSMinX(band)<MIN(NSMaxX(box),NSMaxX(prev)) &&
                        NSMaxX(band)>MAX(NSMinX(box),NSMinX(prev)) &&
                        arAlignedText(band,box) && arAlignedText(band,prev)) {
                        connected=YES; break;
                    }
                }
                if (!connected) { j++; continue; }
            }
            box=NSUnionRect(box,prev);
            runs[j]=runs[--n];
        }
        runs[n++]=(ARTextRun){box,YES};
    }
    for (NSUInteger i=firstVision;i<n;i++) {
        NSRect box=runs[i].box;
        CGFloat covered=0;
        int parts=0;
        for (NSUInteger j=0;j<firstVision;j++) {
            NSRect prev=runs[j].box;
            if (!NSIntersectsRect(box,prev) || !arAlignedText(box,prev)) continue;
            NSRect common=NSIntersectionRect(box,prev);
            covered+=NSWidth(common);
            parts++;
        }
        if (parts>1 && covered<NSWidth(box)-NSHeight(box)*(parts-1) && NSHeight(box)<36) {
            runs[i].box=NSZeroRect;
            continue;
        }
        for (NSUInteger j=0;j<firstVision;j++) {
            NSRect prev=runs[j].box;
            if (!NSIntersectsRect(box,prev) || !arAlignedText(box,prev)) continue;
            BOOL crossing=NO;
            for (NSUInteger k=firstVision;k<n;k++) {
                if (i!=k && NSIntersectsRect(prev,runs[k].box) && arAlignedText(prev,runs[k].box)) {
                    crossing=YES; break;
                }
            }
            if (crossing) continue;
            box=NSUnionRect(box,prev);
            runs[j].box=NSZeroRect;
        }
        runs[i].box=box;
    }
    NSMutableArray *out=[NSMutableArray arrayWithCapacity:n];
    for (NSUInteger j=0;j<n;j++)
        if (!NSIsEmptyRect(runs[j].box)) arAddFill(out,runs[j].box,runs[j].vision ? @"SlideText":@"InkLine",L(@"文本行",@"Text line"));
    free(runs);
    return out;
}

static BOOL arInsideText(NSRect rect,NSArray *lines) {
    for (NSDictionary *node in lines) {
        NSRect line=[node[@"rect"] rectValue];
        if (NSWidth(line)<NSWidth(rect)*1.8 || NSHeight(line)<NSHeight(rect)*.95) continue;
        if (NSContainsRect(NSInsetRect(line,-2,-2),rect)) return YES;
    }
    return NO;
}

static NSArray *arTrimMarkers(NSArray *lines,NSArray *fills) {
    if (![fills.firstObject[@"meta"][@"role"] isEqual:@"VisualMarker"]) return lines;
    NSMutableArray *adjusted=[NSMutableArray arrayWithCapacity:lines.count];
    for (NSDictionary *node in lines) {
        NSRect r=[node[@"rect"] rectValue];
        for (NSDictionary *fill in fills) {
            if (![fill[@"meta"][@"role"] isEqual:@"VisualMarker"]) break;
            NSRect m=[fill[@"rect"] rectValue];
            if (!arAlignedText(r,m) || !NSIntersectsRect(r,m) || NSWidth(r)<NSWidth(m)+12) continue;
            if (fabs(NSMinX(r)-NSMinX(m))<7) {
                r.size.width=NSMaxX(r)-NSMaxX(m)-1;
                r.origin.x=NSMaxX(m)+1;
            } else if (fabs(NSMaxX(r)-NSMaxX(m))<7)
                r.size.width=NSMinX(m)-NSMinX(r)-1;
        }
        if (NSEqualRects(r,[node[@"rect"] rectValue])) [adjusted addObject:node];
        else if (NSWidth(r)>=8) arAddFill(adjusted,r,node[@"meta"][@"role"],node[@"label"]);
    }
    return adjusted;
}

// Compare each line with the *last line* of a paragraph, not its bounding
// rectangle. A wide title must not glue both columns into a single selection.
static NSArray *arGroupTextLines(NSArray *lines,CGFloat area) {
    NSArray *sorted=[lines sortedArrayUsingComparator:^NSComparisonResult(NSDictionary *a,NSDictionary *b) {
        NSRect ra=[a[@"rect"] rectValue],rb=[b[@"rect"] rectValue];
        if (NSMinY(ra)!=NSMinY(rb)) return NSMinY(ra)<NSMinY(rb) ? NSOrderedAscending:NSOrderedDescending;
        if (NSMinX(ra)==NSMinX(rb)) return NSOrderedSame;
        return NSMinX(ra)<NSMinX(rb) ? NSOrderedAscending:NSOrderedDescending;
    }];
    typedef struct { NSRect bounds,last; NSUInteger count; } Paragraph;
    NSUInteger n=MIN(sorted.count,1500);
    if (n<2) return @[];
    Paragraph *paragraphs=calloc(n,sizeof(Paragraph));
    if (!paragraphs) return @[];
    NSUInteger used=0;
    for (NSUInteger i=0;i<n;i++) {
        NSRect r=[sorted[i][@"rect"] rectValue];
        NSInteger selected=-1;
        CGFloat best=CGFLOAT_MAX;
        for (NSUInteger j=used;j>0;j--) {
            Paragraph *p=paragraphs+j-1;
            NSRect prev=p->last;
            CGFloat height=MIN(NSHeight(prev),NSHeight(r));
            CGFloat gap=NSMinY(r)-NSMaxY(prev);
            if (p->count>=12 || height<1 || gap>height*.85 || gap<-height*.45 ||
                MAX(NSHeight(prev),NSHeight(r))>height*1.44) continue;
            CGFloat left=fabs(NSMinX(prev)-NSMinX(r));
            CGFloat overlap=MIN(NSMaxX(prev),NSMaxX(r))-MAX(NSMinX(prev),NSMinX(r));
            CGFloat minWidth=MIN(NSWidth(prev),NSWidth(r));
            if (overlap<minWidth*.52 || (left>height*1.8 && fabs(NSMidX(prev)-NSMidX(r))>height)) continue;
            CGFloat score=left+fabs(gap);
            if (score<best) { best=score; selected=j-1; }
        }
        if (selected<0) paragraphs[used++]=(Paragraph){r,r,1};
        else {
            Paragraph *p=paragraphs+selected;
            p->bounds=NSUnionRect(p->bounds,r);
            p->last=r;
            p->count++;
        }
    }
    NSMutableArray *out=[NSMutableArray array];
    for (NSUInteger i=0;i<used;i++) {
        NSRect r=NSInsetRect(paragraphs[i].bounds,-4,-3);
        if (paragraphs[i].count>=2 && NSWidth(r)*NSHeight(r)<=area*.72)
            arAddFill(out,r,@"SlideTextBlock",L(@"段落",@"Paragraph"));
    }
    free(paragraphs);
    return out;
}
