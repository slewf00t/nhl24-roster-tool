// Draws the app icon (a puck on ice, our own drawing) as a 1024 x 1024 PNG: swift icon.swift <out.png>
import Cocoa

let n = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                           isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> NSColor { NSColor(deviceRed: r / 255, green: g / 255, blue: b / 255, alpha: 1) }

let tile = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
NSGradient(starting: rgb(16, 44, 92), ending: rgb(38, 104, 178))!.draw(in: tile, angle: 90)
tile.addClip()
rgb(236, 243, 250).setFill()
NSRect(x: 100, y: 100, width: 824, height: 300).fill()
rgb(200, 32, 47).setFill()
NSRect(x: 100, y: 388, width: 824, height: 24).fill()
let edge = NSBezierPath()
edge.append(NSBezierPath(ovalIn: NSRect(x: 262, y: 300, width: 500, height: 190)))
edge.append(NSBezierPath(rect: NSRect(x: 262, y: 395, width: 500, height: 130)))
rgb(14, 16, 20).setFill()
edge.fill()
rgb(44, 48, 56).setFill()
NSBezierPath(ovalIn: NSRect(x: 262, y: 430, width: 500, height: 190)).fill()
NSGraphicsContext.current!.flushGraphics()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
