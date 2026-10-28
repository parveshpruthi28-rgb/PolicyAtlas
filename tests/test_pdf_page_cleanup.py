"""Catch retained page layouts before document-level cleanup can hide them."""
import pytest
from pdfplumber.page import CroppedPage, Page
from pdfplumber.pdf import PDF

from app.commission_parser import extract_commission
from app.parser import ExtractionError, extract_nb
from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example, make_pdf


@pytest.mark.parametrize('kind', ['nb', 'commission'])
@pytest.mark.parametrize('fail', [False, True])
def test_parser_releases_pages_and_header_crops_before_document_close(monkeypatch, kind, fail):
    original_words = Page.extract_words
    original_text = Page.extract_text
    original_crop = Page.crop
    original_close = PDF.close
    crops = []
    visited = []
    close_states = []

    def assert_released(page):
        assert all(name not in page.__dict__ for name in Page.cached_properties)

    def check_page(page):
        for other in page.pdf.pages:
            if other is not page:
                assert_released(other)
        visited.append(page.page_number)

    def checked_words(page, *args, **kwargs):
        check_page(page)
        words = original_words(page, *args, **kwargs)
        if fail:
            raise ValueError('Injected failure after page allocation')
        return words

    def checked_text(page, *args, **kwargs):
        if not isinstance(page, CroppedPage):
            check_page(page)
        text = original_text(page, *args, **kwargs)
        if fail and not isinstance(page, CroppedPage):
            raise ValueError('Injected failure after page allocation')
        return text

    def checked_crop(page, *args, **kwargs):
        crop = original_crop(page, *args, **kwargs)
        crops.append(crop)
        return crop

    def checked_close(pdf):
        close_states.append(all(name not in page.__dict__ for page in [*pdf.pages, *crops] for name in Page.cached_properties))
        return original_close(pdf)

    monkeypatch.setattr(PDF, 'close', checked_close)
    if kind == 'nb':
        monkeypatch.setattr(Page, 'extract_words', checked_words)
        parser, data = extract_nb, make_pdf([example()])
    else:
        monkeypatch.setattr(Page, 'extract_text', checked_text)
        monkeypatch.setattr(Page, 'crop', checked_crop)
        parser, data = extract_commission, make_commission_pdf([
            commission_row(), commission_row('000000002'), commission_row('000000003'),
        ], per_page=1, agent_code='LIC0007')
    if fail:
        with pytest.raises(ExtractionError):
            parser(data)
        assert visited == [1]
    else:
        result = parser(data)
        assert visited == ([1] if kind == 'nb' else [1, 2, 3])
        assert len(result.rows) == len(visited)
        if kind == 'commission':
            assert len(crops) == 3
            assert all(row['agent_code'] == '0007' for row in result.rows)
    assert close_states and all(close_states)


def test_nb_footer_preflight_releases_layout_on_failure(monkeypatch):
    original_text = Page.extract_text
    original_close = PDF.close

    close_states = []

    def fail_read(page, *args, **kwargs):
        original_text(page, *args, **kwargs)
        raise ValueError('Injected footer read failure')

    def checked_close(pdf):
        close_states.append(all(name not in pdf.pages[-1].__dict__ for name in Page.cached_properties))
        return original_close(pdf)

    monkeypatch.setattr(Page, 'extract_text', fail_read)
    monkeypatch.setattr(PDF, 'close', checked_close)
    with pytest.raises(ExtractionError):
        extract_nb(make_pdf([example()]))
    assert close_states and all(close_states)
