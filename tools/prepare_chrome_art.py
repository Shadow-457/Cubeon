"""Prepare small frosted copies of bundled artwork; no runtime GPU filter."""
from pathlib import Path
import sys
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cubeon.version_art import frost_cover


def main(names=()):
    source = ROOT / 'assets/version-art'
    destination = source / 'blurred'
    destination.mkdir(exist_ok=True)
    count = 0
    files = [source / f'{name}.webp' for name in names] if names else sorted(source.glob('*.webp'))
    for path in files:
        with Image.open(path) as artwork:
            frost = frost_cover(artwork)
            frost.save(destination / path.name, format='WEBP', quality=80, method=6)
        count += 1
    print(f'Prepared {count} frosted covers')


if __name__ == '__main__':
    main(sys.argv[1:])
