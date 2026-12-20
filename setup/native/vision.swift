import Foundation
import Vision
import AppKit

struct Line: Codable {
    let text: String
    let confidence: Float
    let x, y, w, h: Double
}
func scan(_ name: String) throws -> [Line] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.automaticallyDetectsLanguage = true
    request.usesLanguageCorrection = true
    request.minimumTextHeight = 0.011
    try VNImageRequestHandler(url: URL(fileURLWithPath:name)).perform([request])
    return (request.results ?? []).compactMap { ob in
        guard let candidate = ob.topCandidates(1).first, candidate.confidence >= 0.24 else { return nil }
        let r = ob.boundingBox
        return Line(text:candidate.string, confidence:candidate.confidence,x:r.minX,y:1-r.maxY,w:r.width,h:r.height)
    }
}

struct Layer: Decodable {
    let text: String
    let box: [CGFloat]
    let path: String
}
struct Canvas: Decodable {
    let width, height:Int
    let layers:[Layer]
}
func render(_ item: Layer, _ c: Canvas) throws {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:c.width,pixelsHigh:c.height,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    let ctx = NSGraphicsContext(bitmapImageRep:bitmap)!
    NSGraphicsContext.saveGraphicsState()
    defer { NSGraphicsContext.restoreGraphicsState() }
    NSGraphicsContext.current = ctx
    let w = CGFloat(c.width), h = CGFloat(c.height)
    NSColor.clear.setFill()
    NSRect(x:0,y:0,width:w,height:h).fill(using:.copy)
    if !item.text.isEmpty {
        let b = item.box
        let pad = min(w,h)*0.021
        var size = min(w*0.055,h*0.053)
        let style = NSMutableParagraphStyle()
        style.alignment = .center
        style.lineBreakMode = .byWordWrapping
        let options: NSString.DrawingOptions = [.usesLineFragmentOrigin, .usesFontLeading]
        func layout(_ fontSize: CGFloat) -> (NSAttributedString,CGRect) {
            let str = NSAttributedString(string:item.text, attributes: [.font:NSFont.systemFont(ofSize:fontSize,weight:.semibold),.paragraphStyle:style,.foregroundColor:NSColor.white])
            let bounds = str.boundingRect(with: NSSize(width:w*0.91,height:h*2),options:options)
            return (str,bounds)
        }
        var (str,bounds) = layout(size)
        while (bounds.height > h*0.21 || bounds.width > w*0.92 || bounds.height > size*3.9) && size > min(w,h)*0.021 {
            size -= 1
            (str,bounds) = layout(size)
        }
        if bounds.height > h*0.4 { throw NSError(domain:"CaptionTooLong",code:1) }
        let bw = min(w,max(bounds.width + pad*2, max(b[2],1-b[0],0.5)*2*w - w + pad*1.6))
        let bh = min(h*0.75,max(bounds.height+pad, (b[3]-b[1])*h+pad*1.6))
        let middle = (1-(b[1]+b[3])/2)*h
        let by = max(0,min(h*0.75-bh,middle-bh/2))
        let box = NSRect(x:(w-bw)/2,y:by,width:bw,height:bh)
        NSColor(deviceRed:0.055,green:0.066,blue:0.09,alpha:1).setFill()
        NSBezierPath(roundedRect:box,xRadius:pad*0.52,yRadius:pad*0.52).fill()
        str.draw(with:NSRect(x:w*0.045,y:by+(bh-bounds.height)/2-1,width:w*0.91,height:bounds.height+2),options:options)
    }
    ctx.flushGraphics()
    try bitmap.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:item.path))
}
let args = CommandLine.arguments
if args[1] == "scan" {
    for path in args.dropFirst(2) {
        try autoreleasepool {
            let data = try JSONEncoder().encode(scan(path))
            print(String(decoding:data,as:UTF8.self))
        }
    }
} else if args[1] == "languages" {
    print(try VNRecognizeTextRequest().supportedRecognitionLanguages().joined(separator:" "))
} else if args[1] == "draw" {
    let c = try JSONDecoder().decode(Canvas.self, from:Data(contentsOf:URL(fileURLWithPath:args[2])))
    for item in c.layers { try autoreleasepool { try render(item,c) } }
}
