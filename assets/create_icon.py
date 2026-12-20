from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "assets" / "icon.ico"
SCALE = 4
SIZE = 1024
GRAPHITE = (24, 23, 21, 255)
GRAPHITE_EDGE = (50, 47, 43, 255)
AMBER = (245, 158, 11, 255)


def main() -> None:
    image = Image.new("RGBA", (SIZE * SCALE, SIZE * SCALE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def points(values):
        return [(x * SCALE, y * SCALE) for x, y in values]

    draw.rounded_rectangle(
        (28 * SCALE, 28 * SCALE, 996 * SCALE, 996 * SCALE),
        radius=224 * SCALE,
        fill=GRAPHITE_EDGE,
    )
    draw.rounded_rectangle(
        (44 * SCALE, 44 * SCALE, 980 * SCALE, 980 * SCALE),
        radius=208 * SCALE,
        fill=GRAPHITE,
    )

    anvil = [
        (174, 374), (386, 374), (422, 334), (678, 334), (726, 382),
        (852, 382), (832, 462), (746, 492), (692, 620), (796, 690),
        (796, 770), (286, 770), (286, 690), (392, 620), (344, 492),
        (174, 462),
    ]
    draw.polygon(points(anvil), fill=AMBER)
    draw.line(points([(422, 343), (678, 343)]), fill=(255, 190, 64, 255), width=9 * SCALE)

    bolt = [(568, 426), (482, 548), (548, 548), (500, 676), (646, 514), (572, 514)]
    draw.polygon(points(bolt), fill=GRAPHITE)
    draw.polygon(points([(597, 424), (670, 424), (598, 511), (652, 511), (526, 651), (561, 555), (503, 555)]), fill=AMBER)

    final = image.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    final.save(
        OUTPUT,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)],
    )


if __name__ == "__main__":
    main()
