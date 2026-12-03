#!/usr/bin/env python3
"""Render the Mango Control Hub's copper, solder mask and silkscreen from its Gerber files.

Writes board-top.jpg and board-bottom.jpg, which build-control-board.py wraps onto
the top and bottom faces of the 3D board. The bottom image is drawn as seen from
below, so its text reads the right way round.

Requires: pip install gerbonara pillow, plus Node.js with Playwright (Chromium),
which turns the drawing into pixels.
"""
import argparse
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

PIXELS_PER_MM = 16
# Layer colours. Eight-digit values end in an alpha channel.
COLORS = {
    'copper': '#d6d3c4',
    'mask': '#06481ad9',        # green solder mask
    'paste': '#b9bcc0',
    'silk': '#f4f4ee',
    'drill': '#1e241f',
    'outline': '#F0C000',
}
RASTERISE = r'''
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const [source, target, width, height] = [process.argv[1], process.argv[2], +process.argv[3], +process.argv[4]];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width, height } });
  const data = fs.readFileSync(source).toString('base64');
  await page.setContent(`<body style="margin:0"><img style="display:block;width:${width}px;height:${height}px" src="data:image/svg+xml;base64,${data}"></body>`);
  await page.waitForFunction(() => document.images[0].complete && document.images[0].naturalWidth > 0);
  await page.screenshot({ path: target });
  await browser.close();
})();
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('gerbers', type=Path, help='Gerber export from EasyEDA Pro: the zip file or its extracted folder')
    parser.add_argument('destination', type=Path, help='Folder for board-top.jpg and board-bottom.jpg')
    options = parser.parse_args()

    try:
        from gerbonara import LayerStack
        from gerbonara.utils import MM
        from PIL import Image
    except ImportError:
        sys.exit('This script needs: pip install gerbonara pillow')

    warnings.filterwarnings('ignore')
    stack = LayerStack.open(options.gerbers)
    # Use the centre line of the outline, which is the true board edge.
    xs, ys = [], []
    for polygon in stack.outline_polygons(unit=MM):
        for segment in polygon:
            xs += [segment.x1, segment.x2]
            ys += [segment.y1, segment.y2]
    if not xs:
        sys.exit('No board outline layer found in the Gerber files')
    bounds = ((min(xs), min(ys)), (max(xs), max(ys)))
    width_mm, height_mm = bounds[1][0] - bounds[0][0], bounds[1][1] - bounds[0][1]
    width, height = round(width_mm * PIXELS_PER_MM), round(height_mm * PIXELS_PER_MM)

    options.destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        for side in ('top', 'bottom'):
            drawing = Path(folder) / f'{side}.svg'
            picture = Path(folder) / f'{side}.png'
            drawing.write_text(str(stack.to_pretty_svg(side=side, force_bounds=bounds, colors=COLORS)))
            subprocess.run(['node', '-e', RASTERISE, str(drawing), str(picture), str(width), str(height)], check=True)
            target = options.destination / f'board-{side}.jpg'
            Image.open(picture).convert('RGB').save(target, quality=86, optimize=True)
            print(f'{target.name}: {width} x {height} px, {target.stat().st_size:,} bytes')
    print(f'Board size from the outline: {width_mm:.2f} x {height_mm:.2f} mm')


if __name__ == '__main__':
    main()
