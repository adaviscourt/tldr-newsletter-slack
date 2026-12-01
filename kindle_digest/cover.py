"""Create readable, edition-specific cover art without model calls."""

from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _font(size, bold=False, mono=False):
    family = 'DejaVuSansMono' if mono else 'DejaVuSans'
    suffix = '-Bold' if bold else ''
    names = [f'{family}{suffix}.ttf',
             f'/usr/share/fonts/truetype/dejavu/{family}{suffix}.ttf',
             '/System/Library/Fonts/Supplemental/' + ('Arial Bold.ttf' if bold else 'Arial.ttf')]
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    raise RuntimeError('Cover fonts unavailable; install the DejaVu Sans fonts')


def _fit(draw, text, size, width, **style):
    while size > 12:
        font = _font(size, **style)
        bounds = draw.textbbox((0, 0), text, font=font)
        if bounds[2] - bounds[0] <= width:
            return font
        size -= 2
    return _font(size, **style)


def render_cover(digest, path):
    """Write a raster cover with clear text at Kindle thumbnail size."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    paper, ink = '#F5F3ED', '#181B1B'
    image = Image.new('RGB', (1600, 2560), paper)
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 1559, 2519), outline=ink, width=6)
    labels = ' + '.join(name.upper() for name in digest['dates'])
    draw.text((140, 165), labels, font=_fit(draw, labels, 58, 1320, mono=True), fill=ink, anchor='lt')
    draw.line((140, 290, 1460, 290), fill=ink, width=6)
    draw.text((122, 430), 'TLDR', font=_fit(draw, 'TLDR', 400, 1340, bold=True), fill=ink, anchor='lt')
    draw.text((135, 900), 'BRIEF', font=_fit(draw, 'BRIEF', 265, 1320, bold=True), fill=ink, anchor='lt')

    latest = date.fromisoformat(max(digest['dates'].values()))
    months = ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC')
    day = f'{months[latest.month - 1]} {latest.day:02d}'
    draw.rectangle((140, 1280, 1460, 1690), fill=ink)
    draw.text((200, 1350), day, font=_font(150, bold=True), fill=paper, anchor='lt')
    draw.text((206, 1560), str(latest.year), font=_font(70, mono=True), fill=paper, anchor='lt')

    for index, (newsletter, edition_date) in enumerate(digest['dates'].items()):
        y = 1810 + index * 80
        label = newsletter.upper()
        draw.text((140, y), label, font=_fit(draw, label, 48, 650, bold=True), fill=ink, anchor='lt')
        draw.text((1460, y), edition_date, font=_font(48, mono=True), fill=ink, anchor='rt')
    draw.line((140, 2270, 1460, 2270), fill=ink, width=4)
    count = len(digest['picks'])
    caption = f'{count} ARTICLE' + ('' if count == 1 else 'S')
    draw.text((140, 2340), caption, font=_font(64, bold=True), fill=ink, anchor='lt')
    image.save(path, format='PNG', optimize=True, dpi=(300, 300))
    return path
