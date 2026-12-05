"""The pure functions a regression slips through first (FIX_PLAN SB-25 / SB-44). Run by build.ps1 before anything is
deployed: `python -m unittest discover -s tests`. No network, no Gemini, no database writes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
sys.argv = ['test']


class SourceTag(unittest.TestCase):
    def test_platform_ids(self):
        import core
        self.assertEqual(core.source_tag('https://www.facebook.com/reel/1124345660578699', 22), 'FB 1124345660578699 · P22')
        self.assertEqual(core.source_tag('https://www.facebook.com/share/r/1Fezf6ihze/'), 'FB 1Fezf6ihze')
        self.assertEqual(core.source_tag('https://youtu.be/dQw4w9WgXcQ?si=abc'), 'YT dQw4w9WgXcQ')
        self.assertEqual(core.source_tag('https://www.instagram.com/reel/C1a2b3D4/'), 'IG C1a2b3D4')


class TranscriptReview(unittest.TestCase):
    def test_commentary_is_not_speech(self):
        import analysis
        for t in ['The transcript does not contain any mention of diabetes.', '[Music]', 'I cannot transcribe this audio.',
                  'There is no speech in this clip.', 'Unfortunately, this part has no audible dialogue.']:
            self.assertTrue(analysis.is_meta_line(t), t)
        for t in ['This cream does not contain steroids.', 'I cannot believe they sell this.', 'I am sorry for your loss, he said.',
                  'There is no cure for diabetes in Ayurveda, he says.']:
            self.assertFalse(analysis.is_meta_line(t), t)


class References(unittest.TestCase):
    def test_citation_in_malayalam_text(self):
        import report_shorts as rs
        c = rs.citations('Cochrane review (Ngamjarus et al., 2010) വിശ്വസനീയമായ തെളിവ് കണ്ടില്ല.')
        self.assertEqual((c[0][0], c[0][1]), ('Ngamjarus', 2010))

    def test_description_block_lists_studies_and_named_sources(self):
        import report_shorts as rs
        ref = {'cite': 'Ngamjarus et al. 2010', 'title': 'Roselle for hypertension', 'journal': 'Cochrane Database', 'url': 'https://doi.org/10.1002/x'}
        block = rs._ref_lines([ref], 'Malayalam', ['WHO 2015 guideline on sugars', 'CDC advice on infant botulism'])
        self.assertIn(rs.REF_HEAD['Malayalam'], block)
        self.assertIn('1. Ngamjarus et al. 2010', block)
        self.assertIn('• WHO 2015 guideline on sugars', block)
        self.assertEqual(rs._ref_lines([], 'English', []), '')
        # Named sources alone still produce the block: the description says everything the voice said.
        self.assertIn('• CDC', rs._ref_lines([], 'English', ['CDC advice on infant botulism']))


class ChemicalFormulas(unittest.TestCase):
    def test_formulas_are_spelled_in_malayalam(self):
        import tts
        self.assertEqual(tts.chemical_spoken('H2O'), 'എച്ച് ടൂ ഓ')
        self.assertEqual(tts.chemical_spoken('CO2 കൂടുന്നു'), 'സി ഓ ടൂ കൂടുന്നു')
        self.assertEqual(tts.chemical_spoken('NaCl'), 'എൻ ഏ സി എൽ')
        self.assertEqual(tts.chemical_spoken('C6H12O6.'), 'സി സിക്സ് എച്ച് ട്വെൽവ് ഓ സിക്സ്.')
        for plain in ('No', 'Hi', 'I', 'A', 'Dr', 'Steps'):
            self.assertEqual(tts.chemical_spoken(plain), plain)
        said, shown, counts = tts.malayalam_spoken('അതേ H2O തന്നെ.')
        self.assertEqual(shown, ['അതേ', 'H2O', 'തന്നെ.'])
        self.assertEqual(counts, [1, 3, 1])


class Chunks(unittest.TestCase):
    def test_points_become_shorts_of_five(self):
        import report_shorts as rs
        self.assertEqual(rs.chunks_of(list('abcdefg'), 5), [list('abcde'), list('fg')])
        self.assertEqual(rs.chunks_of(list('abc'), 5), [list('abc')])
        self.assertEqual(rs.chunks_of(list('abcdefghij'), 5), [list('abcde'), list('fghij')])
        self.assertEqual(rs.chunks_of([], 5), [[]])


class OnScreenText(unittest.TestCase):
    def test_what_is_pixelated(self):
        import privacy
        yes = ['Call 98470 12345', '@chef_nalan', 'www.nalanskitchen.com', 'nalan@gmail.com', 'Opp. Lulu Mall, Edappally', 'Kochi 682024', 'NalanFoods pure ghee']
        no = ['ചക്ക പുഴുങ്ങിയാൽ മതി', 'Type 2 diabetes', 'UKPDS 34 (Lancet 1998)', '2.5 kg']
        for t in yes:
            self.assertTrue(privacy.sensitive(t, words=['nalanfoods'], everything=False), t)
        for t in no:
            self.assertFalse(privacy.sensitive(t, words=['nalanfoods'], everything=False), t)
        self.assertTrue(privacy.sensitive('anything', words=[], everything=True))


class UsageDictionary(unittest.TestCase):
    def test_exact_words_are_replaced_and_prompt_lists_them(self):
        import usage, db
        saved = db.get_setting('usage')
        try:
            db.set_setting('usage', [{'avoid': 'സങ്കീർണതകൾ', 'use': 'complications', 'note': 'medical'}, {'avoid': 'ഗവേഷണം', 'use': 'research'}])
            self.assertEqual(usage.apply('സങ്കീർണതകൾ ഉണ്ടാകും. ഗവേഷണം പറയുന്നു.'), 'complications ഉണ്ടാകും. research പറയുന്നു.')
            self.assertEqual(usage.apply('സങ്കീർണതകളും'), 'സങ്കീർണതകളും')   # an inflected form is the prompt's job, not a blind cut
            self.assertIn('never "സങ്കീർണതകൾ" — write "complications" (medical)', usage.prompt_block())
            db.set_setting('usage', [])
            self.assertEqual(usage.prompt_block(), '')
        finally:
            db.set_setting('usage', saved)


class OwnPronunciation(unittest.TestCase):
    def test_settings_table_wins_and_is_whole_word(self):
        import tts, db
        saved = db.get_setting('pronounce')
        try:
            db.set_setting('pronounce', {'Malayalam': {'ISRO': 'ഇസ്രോ', 'Nalan': 'നളൻ'}, 'Both': {'H2O': 'water'}})
            self.assertEqual(tts.pronounce('ISRO Nalan Isrox', 'Malayalam'), 'ഇസ്രോ നളൻ Isrox')
            self.assertEqual(tts.pronounce('H2O', 'English'), 'water')
            self.assertEqual(tts.pronounce('isro', 'English'), 'isro')
        finally:
            db.set_setting('pronounce', saved)


class ChannelPlug(unittest.TestCase):
    def test_handle_is_shown_but_the_name_is_said(self):
        import tts
        said, shown, counts = tts.english_spoken('Support the channel @kaippscafe!!')
        self.assertEqual(shown[-1], '@kaippscafe!!')
        self.assertEqual(said, 'Support the channel Kaipps Cafe!')
        self.assertEqual(counts, [1, 1, 1, 2])
        said, shown, counts = tts.malayalam_spoken('Channel-നെ support ചെയ്യൂ — @kaippscafe!!')
        self.assertTrue(said.endswith('കൈപ്പ്സ് കഫെ!'), said)
        self.assertEqual(shown[-1], '@kaippscafe!!')
        # PRIME DIRECTIVE: every form of the name in a Malayalam script is said കൈപ്പ്സ് കഫെ; the card shows what was written.
        said, shown, counts = tts.malayalam_spoken('Kaipps Cafe പരിശോധിക്കുന്നു. KaippsCafe-യുടെ video.')
        self.assertTrue(said.startswith('കൈപ്പ്സ് കഫെ പരിശോധിക്കുന്നു'), said)
        self.assertIn('കൈപ്പ്സ് കഫെ', said.split('.')[1])
        self.assertEqual(shown[:2], ['Kaipps', 'Cafe'])
        self.assertEqual(counts[:2], [1, 1])
        said, shown, _ = tts.malayalam_spoken('UNESCO-യുടെ പട്ടികയിൽ.')
        self.assertTrue(said.startswith('യുനെസ്കോ'), said)
        self.assertEqual(shown[0], 'UNESCO-യുടെ')


class ToneTag(unittest.TestCase):
    def test_tag_is_cut_from_the_alignment(self):
        import tts
        chars = list('[sarcastic] hi')
        al = {'characters': chars, 'character_start_times_seconds': [i * 0.1 for i in range(len(chars))],
              'character_end_times_seconds': [(i + 1) * 0.1 for i in range(len(chars))]}
        cut = tts.strip_tag(al, '[sarcastic]')
        self.assertEqual(''.join(cut['characters']), 'hi')
        self.assertAlmostEqual(cut['character_start_times_seconds'][0], 1.2)
        self.assertEqual(tts.strip_tag(al, ''), al)
        self.assertEqual(tts.eleven_word_times('hi', cut)[0]['w'], 'hi')


class ElevenWordTimes(unittest.TestCase):
    def test_character_times_become_word_times(self):
        import tts
        al = {'characters': list('hi there'), 'character_start_times_seconds': [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
              'character_end_times_seconds': [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]}
        w = tts.eleven_word_times('hi there', al)
        self.assertEqual([x['w'] for x in w], ['hi', 'there'])
        self.assertEqual((w[0]['s'], w[0]['e'], w[1]['s'], w[1]['e']), (0.0, 0.2, 0.3, 0.8))
        # The shown words differ from what was read (lakh/crore numbers): divided across the spoken span, never empty.
        w = tts.eleven_word_times('1,35,000 രൂപ', al)
        self.assertEqual(len(w), 2)
        self.assertEqual(w[0]['s'], 0.0)
        self.assertAlmostEqual(w[1]['e'], 0.8, places=2)
        self.assertEqual(tts.eleven_word_times('x', {}), [])


class SpeciesMention(unittest.TestCase):
    def test_mention_is_timed_by_its_first_word(self):
        import report_shorts as rs
        words = [{'w': 'അതേ', 's': 0.0, 'e': 0.4}, {'w': 'കപ്പലണ്ടിയും', 's': 0.5, 'e': 1.1}, {'w': 'Chlorella', 's': 1.2, 'e': 1.9},
                 {'w': 'വന്നത്', 's': 2.0, 'e': 2.4}]
        self.assertEqual(rs.mention_time(words, 'കപ്പലണ്ടിയും'), 0.5)
        self.assertEqual(rs.mention_time(words, 'കപ്പലണ്ടി'), 0.5)
        self.assertEqual(rs.mention_time(words, 'chlorella vulgaris'), 1.2)
        self.assertIsNone(rs.mention_time(words, 'peanut'))
        self.assertIsNone(rs.mention_time(words, ''))


class ShortTag(unittest.TestCase):
    def test_short_tag_carries_record_and_short_number(self):
        import report_shorts as rs
        self.assertEqual(rs.short_tag({'url': 'https://www.facebook.com/reel/1124345660578699'}, {'recordId': 22, 'sid': 19}),
                         'FB 1124345660578699 · P22 · S19')




class IdeaRanges(unittest.TestCase):
    def test_runs_are_padded_on_the_outside_only(self):
        import report_shorts
        lines = [{'t': 10.0, 'd': 3.0}, {'t': 13.0, 'd': 2.0}, {'t': 20.0, 'd': 4.0}, {'t': 30.0, 'd': 5.0}, {'t': 35.0, 'd': 2.0}]
        out = report_shorts.idea_ranges([[0, 1], [3, 4]], lines, {'padBefore': 2.0, 'padAfter': 2.0}, 36.0)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0][0], 8.0)           # padBefore on the first run
        self.assertEqual(out[0][1], 15.25)         # the first run ends where its speech ends (ends_of runs on 0.25 s), no pad
        self.assertEqual(out[1][0], 30.0)          # the second run starts on its line, no pad
        self.assertEqual(out[1][1], 36.0)          # padAfter, clamped to the duration
        self.assertIsNone(report_shorts._line_at(lines, 5.0))
        self.assertEqual(report_shorts._line_at(lines, 21.0), 2)


class TakeEdit(unittest.TestCase):
    def test_islands_bridge_breaths_and_drop_clicks(self):
        import numpy as np
        import takes
        env = np.full(400, -70.0)                  # 4 s of room
        env[50:150] = -20                          # 0.5–1.5 s speech
        env[170:250] = -20                         # a 0.2 s breath later: the same phrase
        env[300:305] = -20                         # a 50 ms click
        self.assertEqual(takes.islands(env), [(0.5, 2.5)])

    def test_sentences_heading_first(self):
        import takes
        self.assertEqual(takes.sentences('Head line\nOne. Two?\nThree'), ['Head line', 'One.', 'Two?', 'Three'])

    SCRIPT = ['ഇതിന്റെ വേര് Bhagavad Gita 17 തരംതിരിവാണ്, പിന്നീട് yoga guna theory ആക്കി.',
              'എന്തിന് 40, എന്തിന് സ്ത്രീകൾ മാത്രം എന്ന് video-യിൽ പറയുന്നില്ല.',
              'ഒരു ഭക്ഷണം satvik ആണോ എന്ന് പറയാൻ.']

    def test_last_reading_of_the_same_words_stays(self):
        import takes
        rows = [('ഇതിന്റെ പേര് Bhagavad Gita 17', [1], 'script'),      # misheard word; restarted at "Bhagavad Gita": trimmed
                ('um', [], 'filler'),
                ('Bhagavad Gita 17 തരംതിരിവാണ്', [1], 'script'),
                ('പിന്നീട് yoga guna theory ആക്കി', [1], 'script'),        # the rest of the line after a pause: stays
                ('എന്തിന് 40', [2], 'script'), ('എന്തിന് സ്ത്രീകൾ മാത്രം', [2], 'script'),
                ('എന്തിന് 40', [2], 'script'),                            # whole line again: both earlier phrases go
                ('എന്തിന് സ്ത്രീകൾ മാത്രം എന്ന് video-യിൽ പറയുന്നില്ല', [2], 'script'),
                ('ഒരു ഭക്ഷണം ഒരു ഭക്ഷണം satvik ആണോ', [3], 'script'),      # doubled in one breath: second reading
                ('ഒരു ഭക്ഷണം satvik ആണോ എന്ന് പറയാൻ', [3], 'script')]
        spans = [(k * 3.0, k * 3.0 + 2.0) for k in range(len(rows))]
        j = {'clips': [{'clip': k + 1, 'text': t, 'sentences': s, 'kind': kind} for k, (t, s, kind) in enumerate(rows)]}
        clips, ai = takes.parse_review(j, spans, self.SCRIPT)
        self.assertEqual([c['id'] for c in clips if c['keep']], [1, 3, 4, 7, 8, 10])
        self.assertEqual(clips[0]['w1'], 2)
        self.assertEqual(clips[8]['w0'], 2)
        self.assertEqual(clips[6]['reason'], 'last of 2 attempts')
        self.assertEqual([w for _, _, w in takes.edit_words(takes.segments(clips, 40.0)[:1])], ['ഇതിന്റെ', 'പേര്'])   # as heard, never the script
        self.assertFalse(takes.verdict(clips, self.SCRIPT, ai)['retake'])

    def test_improvised_clip_stays_unless_restarted(self):
        import takes
        rows = [('ഇതിന്റെ വേര് Bhagavad Gita 17 തരംതിരിവാണ്', [1], 'script'),
                ('ഇത് നമ്മൾ എണ്ണി പറയുന്നു', [], 'script'),            # said and not in the script: stays
                ('കണ്ടിട്ട് അഭിപ്രായം', [], 'script'),                  # restarted by the next clip: goes
                ('കണ്ടിട്ട് അഭിപ്രായം അറിയിക്കൂ', [], 'script'),
                ('ആ', [], 'filler')]
        spans = [(k * 3.0, k * 3.0 + 2.0) for k in range(len(rows))]
        j = {'clips': [{'clip': k + 1, 'text': t, 'sentences': s, 'kind': kind} for k, (t, s, kind) in enumerate(rows)]}
        clips, ai = takes.parse_review(j, spans, self.SCRIPT)
        self.assertEqual([c['id'] for c in clips if c['keep']], [1, 2, 4])
        self.assertFalse(takes.verdict(clips, self.SCRIPT, ai)['retake'])

    def test_shared_case_ending_is_not_a_repeat(self):
        import takes
        sents = ['വവ്വാലുകളുടെയും പക്ഷികളുടെ കാഷ്ടവും കാണും, ദിവസവും വാഴയില തിളപ്പിച്ച് കുടിച്ചാൽ']
        j = {'clips': [{'clip': 1, 'text': 'വവ്വാലുകളുടെയും പക്ഷികളുടെയും കാഷ്ടങ്ങളും കാണും.', 'sentences': [1], 'kind': 'script'}]}
        clips, _ = takes.parse_review(j, [(0.0, 3.0)], sents)
        self.assertTrue(clips[0]['keep'])
        self.assertIsNone(clips[0].get('w0'))

    def test_verdict_never_judges_against_the_script(self):
        # Nishad decides what to say (2026-12-04, BUG-2132): lines left unsaid are never a retake or a warning.
        import takes
        j = {'clips': [{'clip': 1, 'text': 'ഒരു ഭക്ഷണം satvik ആണോ എന്ന് പറയാൻ', 'sentences': [3], 'kind': 'script'}], 'notes': 'ok'}
        clips, ai = takes.parse_review(j, [(0.0, 2.0)], self.SCRIPT)
        v = takes.verdict(clips, self.SCRIPT, ai)
        self.assertEqual((v['retake'], v['missing'], v['lines'], v['notes']), (False, [], [], 'ok'))
        self.assertEqual([(a, b) for a, b, _ in takes.segments(clips, 3.0)], [(0.0, 2.18)])   # padded inside the take


class MalayalamSuffixes(unittest.TestCase):
    """BUG-2107: Tokyo-വിൽ is written Tokyo-യിൽ; Nicotine-ന് is shown as written and said Nicotine-ഇന് (നിക്കോട്ടിനിന്)."""
    def test_written_glide(self):
        import tts
        self.assertEqual(tts.ml_suffix_written('Tokyo-വിൽ'), 'Tokyo-യിൽ')
        self.assertEqual(tts.ml_suffix_written('Germany-വിൽ'), 'Germany-യിൽ')
        self.assertEqual(tts.ml_suffix_written('"Moscow-വിലെ,'), '"Moscow-യിലെ,')
        self.assertEqual(tts.ml_suffix_written('Peru-വിൽ'), 'Peru-വിൽ')
        self.assertEqual(tts.ml_suffix_written('Europe-വിൽ'), 'Europe-വിൽ')

    def test_spoken_n(self):
        import tts
        self.assertEqual(tts.ml_suffix_spoken('Nicotine-ന്'), 'Nicotine-ഇന്')
        self.assertEqual(tts.ml_suffix_spoken('Morphine-ന്റെ'), 'Morphine-ഇന്റെ')
        self.assertEqual(tts.ml_suffix_spoken('Tokyo-ന്'), 'Tokyo-ന്')
        said, shown, _ = tts.malayalam_spoken('Tokyo-വിൽ Nicotine-ന് വില.')
        self.assertEqual(shown[:2], ['Tokyo-യിൽ', 'Nicotine-ന്'])
        self.assertTrue(said.startswith('Tokyo-യിൽ Nicotine-ഇന്'))


class ReportLanguage(unittest.TestCase):
    """One report, in the video's own language (Nishad, 2026-12-03): never an automatic English + Malayalam pair."""
    def test_follows_the_video(self):
        import core
        self.assertEqual(core.report_language({'lang': 'ml'}), 'Malayalam')
        self.assertEqual(core.report_language({'lang': 'en'}), 'English')
        self.assertEqual(core.report_language({'lang': ''}), 'English')


class NativePlaceNames(unittest.TestCase):
    """Kerala and India in Malayalam text are Malayalam words (Nishad, 2026-12-05: "Kerala-യിൽ അല്ല കേരളത്തിൽ ആണ് ശരി")."""
    def test_inflected(self):
        import usage
        for a, b in [('Kerala-യിൽ', 'കേരളത്തിൽ'), ('Kerala-ൽ', 'കേരളത്തിൽ'), ('Kerala-യിലെ', 'കേരളത്തിലെ'), ('Kerala-യുടെ', 'കേരളത്തിന്റെ'),
                     ('Kerala-യെ', 'കേരളത്തെ'), ('India-യിൽ', 'ഇന്ത്യയിൽ'), ('Kerala ഒരു', 'കേരളം ഒരു')]:
            self.assertEqual(usage.native(a), b)

    def test_english_left_alone(self):
        import usage
        for t in ('Make in India campaign', 'kerala.gov.in', 'Indian', 'Kerala-based', '#Kerala'):
            self.assertEqual(usage.native(t), t)


class MuhammedNoTitles(unittest.TestCase):
    """The Islamic prophet is "Muhammed" with no title (Nishad's standing rule, 2026-12-05); quotes stay as spoken."""
    def test_titles_dropped(self):
        import usage
        for a, b in [('പ്രവാചകൻ മുഹമ്മദ് പറഞ്ഞു', 'Muhammed പറഞ്ഞു'), ('മുഹമ്മദ് നബിയുടെ ഭാര്യ', 'Muhammed-ന്റെ ഭാര്യ'),
                     ('പ്രവാചകന്റെ ഭൂനയം', 'Muhammed-ന്റെ ഭൂനയം'), ('നബി (സ) പറഞ്ഞു', 'Muhammed പറഞ്ഞു'),
                     ('the Prophet Muhammad (PBUH) said', 'Muhammed said')]:
            self.assertEqual(usage.prophet(a), b)

    def test_left_alone(self):
        import usage
        for t in ("'മുഹമ്മദ് നബി സ്ത്രീവിമോചകൻ' എന്നാണ് വാദം", 'പ്രവാചകന്മാർ', 'വൈക്കം മുഹമ്മദ് ബഷീർ', 'Muhammad Ali Jinnah', "Ibn Sa'd"):
            self.assertEqual(usage.prophet(t), t)


if __name__ == '__main__':
    unittest.main()
