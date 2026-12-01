from datetime import datetime, timezone
from base64 import b64encode
from html import escape
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from .cover import render_cover


def xml(value):
    # EPUB XHTML must not include XML 1.0 control characters.
    return escape(re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value)), quote=True)


def xhtml(title, body):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en"><head>'
            f'<title>{xml(title)}</title><link rel="stylesheet" href="style.css"/>'
            f'</head><body>{body}</body></html>')


def render(digest, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    cover = render_cover(digest, directory / 'cover.png')
    title = "TLDR Brief — " + " / ".join(sorted(set(digest["dates"].values())))
    intro = (f'<h1>{xml(title)}</h1><p>AI + Data engineering</p>'
             '<p>' + xml(", ".join(f"{name.upper()}: {day}" for name, day in digest["dates"].items())) + '</p>'
             f'<p>Reviewed {digest["reviewed_count"]} newsletter items; selected {len(digest["picks"])}.</p>'
             f'<p>{xml(digest["selection_note"])}</p>'
             '<p>Summaries are from TLDR. Relevance notes are generated from those summaries; '
             'original articles have not been independently verified.</p>')
    chapters, nav = [], []
    for rank, article in enumerate(digest["picks"], 1):
        heading = f'{rank}. {article["title"]}'
        body = (f'<h1>{xml(heading)}</h1><p>{xml(article["newsletter"].upper())} · '
                f'{xml(article["date"])} · {xml(article["section"])}</p>'
                f'<h2>Newsletter summary</h2><p>{xml(article["summary"])}</p>'
                f'<h2>Why it matters</h2><p>{xml(article["why_it_matters"])}</p>'
                f'<h2>Next step</h2><p>{xml(article["action"])}</p>'
                f'<p><a href="{xml(article["link"])}">Read the original article</a></p>')
        chapters.append((f'article-{rank}.xhtml', xhtml(heading, body)))
        nav.append(f'<li><a href="article-{rank}.xhtml">{xml(heading)}</a></li>')
    contents = '<ol>' + "".join(nav) + '</ol>'
    intro_page = xhtml(title, intro + '<h2>Contents</h2>' + contents)
    nav_page = xhtml("Contents", '<nav xmlns:epub="http://www.idpf.org/2007/ops" epub:type="toc" '
                     'id="toc"><h1>Contents</h1><ol><li><a href="intro.xhtml">Overview</a></li>' + "".join(nav) + '</ol></nav>')
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest = ''.join(f'<item id="article-{i}" href="{name}" media-type="application/xhtml+xml"/>'
                       for i, (name, _) in enumerate(chapters, 1))
    spine = ''.join(f'<itemref idref="article-{i}"/>' for i in range(1, len(chapters) + 1))
    opf = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="digest-id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           f'<dc:identifier id="digest-id">urn:tldr:{xml(digest["issue_id"])}</dc:identifier>'
           f'<dc:title>{xml(title)}</dc:title><dc:language>en</dc:language>'
           f'<dc:creator>TLDR Brief</dc:creator><meta property="dcterms:modified">{modified}</meta>'
           '<meta name="cover" content="cover-image"/></metadata>'
           '<manifest><item id="intro" href="intro.xhtml" media-type="application/xhtml+xml"/>'
           '<item id="cover-image" href="cover.png" media-type="image/png" properties="cover-image"/>'
           '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           '<item id="css" href="style.css" media-type="text/css"/>' + manifest + '</manifest>'
           '<spine><itemref idref="intro"/>' + spine + '</spine></package>')
    style = ('body{font-family:serif;line-height:1.45}h1{font-size:1.5em;line-height:1.2}'
             'h2{font-size:1.15em;margin-top:1.5em}p{margin:0.7em 0}a{color:inherit}')
    path = directory / 'digest.epub'
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as book:
        book.writestr('mimetype', 'application/epub+zip', compress_type=ZIP_STORED)
        book.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" '
                      'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                      '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                      '</rootfiles></container>')
        for name, content in [('content.opf', opf), ('intro.xhtml', intro_page),
                              ('nav.xhtml', nav_page), ('style.css', style), *chapters]:
            book.writestr('OEBPS/' + name, content)
        book.write(cover, 'OEBPS/cover.png')
    # A single-file preview makes the actual digest easy to inspect on the Mac.
    preview = ('<!doctype html><html lang="en"><meta charset="utf-8">'
               '<meta name="viewport" content="width=device-width,initial-scale=1">'
               f'<title>{xml(title)}</title><style>{style}body{{max-width:42em;margin:3em auto;padding:0 1em}}</style>'
               '<body><img alt="Digest cover" style="display:block;width:100%;max-width:24em;margin:0 auto 3em" '
               'src="data:image/png;base64,' + b64encode(cover.read_bytes()).decode('ascii') + '"/>'
               + intro + ''.join(page.split('<body>', 1)[1].split('</body>', 1)[0]
                                          for _, page in chapters) + '</body></html>')
    (directory / 'preview.html').write_text(preview, encoding='utf-8')
    return path
