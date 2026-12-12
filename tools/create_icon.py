from pathlib import Path

from PIL import Image, ImageDraw


def main():
    artwork = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(artwork)
    draw.rounded_rectangle((5, 5, 250, 250), radius=57, fill="#182430")
    draw.rounded_rectangle((13, 13, 242, 242), radius=50, outline="#3b5c61", width=4)
    draw.rounded_rectangle((61, 68, 194, 206), radius=20, outline="#80ebca", width=13)
    draw.rounded_rectangle((92, 51, 163, 86), radius=12, fill="#80ebca")
    draw.line((96, 137, 119, 159, 159, 115), fill="#80ebca", width=13, joint="curve")
    artwork.save(Path(__file__).resolve().parents[1] / "assets" / "myclipboard.ico",
                 sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main()
