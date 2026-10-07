from jasoseol_agent.charcount import count_chars, normalize, target_range


def test_mode1_include_space_counts_everything_once():
    assert count_chars("가나다 abc", 1, True) == 7


def test_mode1_exclude_space_drops_spaces_and_newlines():
    assert count_chars("가나다 abc\n라", 1, False) == 7


def test_crlf_counts_as_one_with_space():
    # "\r" 1 + "\n"(직전 \r 이라 0) = 1
    assert count_chars("가\r\n나", 1, True) == 3
    assert count_chars("가\n나", 1, True) == 3


def test_byte_modes_weight_multibyte_chars():
    assert count_chars("가a", 2, True) == 3
    assert count_chars("가a", 3, True) == 4
    assert count_chars("가 a", 3, False) == 4


def test_normalize_collapses_blank_lines():
    assert normalize("a\r\n\r\n\r\n\r\nb  ") == "a\n\nb"


def test_target_range():
    assert target_range(1000) == (950, 1000)
    assert target_range(0, unlimited_default=1000) == (850, 1000)
