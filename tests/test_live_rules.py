"""Deterministic live-session rules (no model, no network)."""
from app.live_session import DONE_RE


def test_done_phrases_end_the_sweep():
    for said in ["Okay, I am done.", "I'm done", "I'm finished!", "that's all", "That's it.", "please end the sweep",
                 " Yes. Okay, we're done."]:
        assert DONE_RE.search(said), said


def test_mid_sentence_done_does_not_end_the_sweep():
    for said in ["I'm done with this shelf, moving on", "that's all fiction on this shelf", "am I done yet or",
                 "it's done well", "Yes, in US dollars."]:
        assert not DONE_RE.search(said), said


def test_done_words_allow_end_only_when_user_says_done():
    from app.live_session import DONE_WORDS
    for said in ("Yes, US dollars", "yes", "OK starting now", "this is the area where I stay", "UK pounds"):
        assert not DONE_WORDS.search(said), said
    for said in ("I'm done", "okay I'm finished now", "that's all", "please end the sweep", "let's wrap it up"):
        assert DONE_WORDS.search(said), said


def test_wall_phrases_mark_a_wall():
    from app.live_session import WALL_RE
    for said in ("So this is the first wall", "this is the wall", "wall one", "Wall two, the center wall",
                 "next wall", "that's the left wall", "this is my back wall",
                 "This is Walt 2.", "world free", "wall number three"):
        assert WALL_RE.search(said), said
    for said in ("Yes, US dollars", "these are my books", "the wallet is on the shelf", "I'm done", "well, okay", "the world is big"):
        assert not WALL_RE.search(said), said


def test_spoken_wall_number():
    from app.live_session import spoken_wall_number
    assert spoken_wall_number("This is wall one.") == 1
    assert spoken_wall_number("And this is world two.") == 2
    assert spoken_wall_number("world free") == 3
    assert spoken_wall_number("this is wall one shelf") == 1
    assert spoken_wall_number("second wall") == 2
    assert spoken_wall_number("this is the wall") is None
