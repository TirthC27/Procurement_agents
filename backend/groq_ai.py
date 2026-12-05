"""PDF page helpers shared by the quotation and tender-evidence pipelines.

The former Groq-only bid scoring lived here and in ai_eval.py. Supplier evaluation now runs through the
single SIE-backed engine in routes/demo.py (extraction, catalogue matching, policy, tender evidence).
"""
from contextlib import closing
from io import BytesIO
from threading import Lock

import pypdfium2 as pdfium

# PDFium calls must be serialized across the evaluation worker threads.
pdf_lock = Lock()
image_size = 2200


def encode_image(image):
    image = image.convert("RGB")
    image.thumbnail((image_size, image_size))
    output = BytesIO()
    image.save(output, format="JPEG", quality=90)
    return output.getvalue()


def read_pdf_pages(data, *, max_pages=None):
    pages = []
    with pdf_lock, pdfium.PdfDocument(data) as document:
        if max_pages is not None and len(document) > max_pages:
            raise ValueError(f"PDF exceeds the {max_pages}-page demo limit.")
        for page_index in range(len(document)):
            with closing(document[page_index]) as page, closing(page.get_textpage()) as text_page:
                text = text_page.get_text_bounded().strip()
                if text:
                    pages.append(text)
                    continue

                scale = min(2, image_size / max(page.get_size()))
                with closing(page.render(scale=scale)) as bitmap:
                    pages.append(encode_image(bitmap.to_pil()))
    return pages
