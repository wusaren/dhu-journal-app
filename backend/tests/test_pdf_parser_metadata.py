import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.pdf_parser import (
    clean_corresponding_text,
    extract_paper_info_from_json,
    extract_printed_page_range,
    normalize_citation_text,
    normalize_title_text,
    parse_chinese_authors,
    parse_english_authors,
    synchronize_author_stars,
)


class PrintedPageTests(unittest.TestCase):
    def test_header_page_confirmed_by_subsequent_printed_page(self):
        pages = {4: [{'type': 'header', 'text': '26110000084006'}, {'type': 'header', 'text': '114'}],
                 5: [{'type': 'page_number', 'text': '115'}]}
        self.assertEqual(extract_printed_page_range(pages, 4, 5), (114, 115))

    def test_consistent_interior_pages_recover_both_missing_endpoints(self):
        pages = {3: [{'type': 'page_number', 'text': '115'}],
                 4: [{'type': 'page_number', 'text': '116'}]}
        self.assertEqual(extract_printed_page_range(pages, 2, 5), (114, 117))

    def test_conflicting_or_lone_unconfirmed_number_is_not_a_range(self):
        pages = {0: [{'type': 'header', 'text': '26110000084006'}],
                 1: [{'type': 'page_number', 'text': '115'}],
                 2: [{'type': 'page_number', 'text': '216'}]}
        for end in (0, 1, 2):
            self.assertEqual(extract_printed_page_range(pages, 0, end), (None, None))


class TitleNormalizationTests(unittest.TestCase):
    def test_nested_charge_and_stray_formula_period(self):
        title = r'Polarization Enhancement in $\mathrm { Y ^ { 3 + } } .$ -Doped Bismuth'
        self.assertEqual(normalize_title_text(title), 'Polarization Enhancement in Y3+-Doped Bismuth')

    def test_extra_escaped_commands_and_numeric_fraction(self):
        self.assertEqual(normalize_title_text(r'A $\\\mathrm{Y^{3+}}$-Doped Material'), 'A Y3+-Doped Material')
        self.assertEqual(normalize_title_text(r'A $Zr_{\frac{1}{3}}$ Ceramic'), 'A Zr1/3 Ceramic')

    def test_nested_chemical_formula_and_suffix(self):
        title = r'Water-Soluble NIR-II $\mathrm { { A u } : A g _ { 2 } }$ Te Quantum Dots'
        self.assertEqual(normalize_title_text(title), 'Water-Soluble NIR-II Au:Ag2Te Quantum Dots')

    def test_chinese_title_chemical_formula(self):
        title = '\u533a Au \u2236 ' + r'$\mathbf { A } \mathbf { g } _ { 2 }$ Te'
        self.assertEqual(normalize_title_text(title), '\u533a Au:Ag2Te')

    def test_greek_symbol_is_not_deleted(self):
        self.assertEqual(normalize_title_text(r'$\alpha$-Stable Models'), '\u03b1-Stable Models')

    def test_angle_formula_is_idempotent(self):
        title = r'Medium-Entropy $\mathbf { \langle Z r _ { 1 / 3 } \ H f _ { 1 / 3 } \ W _ { 1 / 3 } \rangle C }$ Ceramic'
        normalized = normalize_title_text(title)
        self.assertIn('Zr1/3', normalized)
        self.assertIn('Hf1/3', normalized)
        self.assertEqual(normalize_title_text(normalized), normalized)

    def test_html_punctuation_is_preserved(self):
        self.assertEqual(normalize_title_text('ROSGPT<sub>:</sub> Control'), 'ROSGPT: Control')
        self.assertEqual(normalize_title_text('Poly<sub>(</sub>Citrate<sub>)</sub> -Based'), 'Poly(Citrate)-Based')

    def test_plain_title_spacing_is_preserved(self):
        self.assertEqual(normalize_title_text('A B Testing for Model 2'), 'A B Testing for Model 2')
        self.assertEqual(normalize_title_text('Jute/ Glass Fiber'), 'Jute/Glass Fiber')

    def test_unsupported_math_is_preserved_for_review(self):
        self.assertIn(r'\custom{x}', normalize_title_text(r'A $\custom{x}$ Model'))


class AuthorNormalizationTests(unittest.TestCase):
    def test_earliest_affiliation_not_first_marker_in_list(self):
        authors = 'SHEN Jiefeng<sup>*</sup>, XUAN Weimin<sup>*</sup> State Key Laboratory of Advanced Fiber Materials, College of Chemistry, Donghua University'
        self.assertEqual(parse_english_authors(authors), 'SHEN Jiefeng*, XUAN Weimin*')

    def test_chinese_earliest_affiliation(self):
        self.assertEqual(parse_chinese_authors('\u5f20\u4e09*, \u674e\u56db \u5b9e\u9a8c\u5ba4 \u4e1c\u534e\u5927\u5b66'), '\u5f20\u4e09*, \u674e\u56db')

    def test_missing_commas_with_multiword_given_names(self):
        self.assertEqual(parse_english_authors('HOSSAIN Khan Rajib* JALIL M Abdul* KHAN Ayub Nabi'),
                         'HOSSAIN Khan Rajib*, JALIL M Abdul*, KHAN Ayub Nabi')

    def test_previous_mineru_broken_markup(self):
        self.assertEqual(parse_english_authors('GUAN Yusupsupsub, sub GUO Furongsupsupsub, sub LIANG Kaisup\u2217supsub, sub JI Yalisupsup'),
                         'GUAN Yu, GUO Furong, LIANG Kai*, JI Yali')

    def test_correspondence_initial_periods_and_long_names(self):
        text = 'Correspondence should be addressed to HOSSAIN Khan Rajib, email: a@example.org; JALIL M. Abdul, email: b@example.org Citation Other text'
        self.assertEqual(clean_corresponding_text(text), 'HOSSAIN Khan Rajib, JALIL M Abdul')
        self.assertEqual(clean_corresponding_text('Correspondence should be addressed to FUAD Khan Md Salman Adib email a@example.org'),
                         'FUAD Khan Md Salman Adib')

    def test_stars_from_exact_correspondence_and_bilingual_alignment(self):
        english, chinese = synchronize_author_stars('HANG Jiahe, HU Chunyan*, LIU Baojiang',
                                                    '\u676d\u4f73\u548c, \u80e1\u6625\u8273*, \u5218\u4fdd\u6c5f',
                                                    'HU Chunyan, LIU Baojiang')
        self.assertEqual(english, 'HANG Jiahe, HU Chunyan*, LIU Baojiang*')
        self.assertEqual(chinese, '\u676d\u4f73\u548c, \u80e1\u6625\u8273*, \u5218\u4fdd\u6c5f*')

    def test_ambiguous_names_or_unequal_lists_are_not_inferred(self):
        english, chinese = synchronize_author_stars('JALIL M Abdul, LIU Baojiang', '\u5218\u4fdd\u6c5f', 'Abdul')
        self.assertEqual(english, 'JALIL M Abdul, LIU Baojiang')
        self.assertEqual(chinese, '\u5218\u4fdd\u6c5f')


class CitationTests(unittest.TestCase):
    def test_missing_formula_digit_is_restored_from_matching_title(self):
        citation = 'Zhang F F, He C L. Water-soluble NIR-II Au \u2236 Ag Te quantum dots[J]. Journal of Donghua University (English Edition), 2026, 43(5): 26-37.'
        normalized = normalize_citation_text(citation, paper_title='Water-Soluble NIR-II Au:Ag2Te Quantum Dots')
        self.assertIn('Au:Ag2Te quantum dots[J]', normalized)
        self.assertEqual(normalize_citation_text(normalized, paper_title='Water-Soluble NIR-II Au:Ag2Te Quantum Dots'), normalized)

    def test_different_numbers_are_not_silently_overwritten(self):
        citation = 'Zhang F F. Ag3Te quantum dots[J]. Journal of Donghua University (English Edition), 2026, 43(5): 26-37.'
        self.assertIn('Ag3Te', normalize_citation_text(citation, paper_title='Ag2Te Quantum Dots'))

    def test_et_al_has_one_period(self):
        citation = 'Huang Z X Zhao Q X Jiang Z Q et al. A title J . Journal of Donghua University English Edition 2026 43 5 14-25.'
        normalized = normalize_citation_text(citation)
        self.assertIn('et al. A title', normalized)
        self.assertNotIn('et al..', normalized)

    def test_full_record_syncs_stars_and_warns_on_damaged_characters(self):
        pages = {0: [
            {'type': 'header', 'text': 'Vol. 43, No. 5 (2026)'},
            {'type': 'header', 'text': 'DOI: 10.19884/j.1672-5220.202502014'},
            {'type': 'page_number', 'text': '1'},
            {'type': 'text', 'text_level': 1, 'text': 'A L\ufffdvy Study'},
            {'type': 'text', 'text': 'TAO Ran, DING Yi*'},
            {'type': 'page_footnote', 'text': 'Correspondence should be addressed to DING Yi email a@example.org'},
            {'type': 'text', 'text_level': 1, 'text': '\u9676\u7136\u7684\u7814\u7a76\u6807\u9898'},
            {'type': 'text', 'text': '\u9676\u7136, \u4e01\u4e00'},
        ]}
        with self.assertLogs('services.pdf_parser', level='WARNING') as logs:
            result = extract_paper_info_from_json(pages, 0, 0)
        self.assertIn('\u4e01\u4e00*', result['chinese_authors'])
        self.assertTrue(any('field=title' in message for message in logs.output))


if __name__ == '__main__':
    unittest.main()
