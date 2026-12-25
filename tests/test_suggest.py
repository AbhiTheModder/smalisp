"""Unit tests for the fuzzy suggestion engine (smalisp.suggest)."""

from smalisp import suggest


class TestOsaDistance:
    def test_zero_for_identical(self):
        assert suggest.osa_distance("const/4", "const/4") == 0

    def test_insertion_deletion_substitution(self):
        assert suggest.osa_distance("cons", "const") == 1
        assert suggest.osa_distance("const", "cons") == 1
        assert suggest.osa_distance("cinst", "const") == 1

    def test_adjacent_transposition_counts_once(self):
        assert suggest.osa_distance("ocnst", "const") == 1
        assert suggest.osa_distance("invoke-vritual", "invoke-virtual") == 1

    def test_cap_rejects_far_names(self):
        assert suggest.osa_distance("cons", "invoke-static", cap=3) is None
        assert suggest.osa_distance("ab", "return-void", cap=2) is None

    def test_cap_limits_close_names(self):
        assert suggest.osa_distance("cons", "const/4", cap=1) is None


class TestSuggest:
    def test_exact_match_is_not_a_typo(self):
        assert suggest.suggest("const/4", suggest.opcode_names()) == []

    def test_cons_suggests_const(self):
        assert suggest.suggest("cons", suggest.opcode_names()) == ["const"]

    def test_cons4_ranks_const4_first(self):
        got = suggest.suggest("cons/4", suggest.opcode_names())
        assert got[0] == "const/4"
        # The distance budget keeps suffix drift out; difflib's ratio used to
        # suggest const/16 (distance 3) alongside const/4 (distance 1).
        assert "const/16" not in got

    def test_transposition(self):
        assert suggest.suggest("ocnst/4", suggest.opcode_names()) == ["const/4"]

    def test_rejects_unrelated_tokens(self):
        assert suggest.suggest("xyzy", suggest.opcode_names()) == []

    def test_deterministic_ties(self):
        got = suggest.suggest("if-eg", suggest.opcode_names())
        assert got[:2] == ["if-eq", "if-ge"]

    def test_directives(self):
        assert suggest.suggest(".supr", suggest.DIRECTIVES) == [".super"]
        assert suggest.suggest(".edn", suggest.DIRECTIVES) == [".end"]

    def test_case_insensitive_token(self):
        assert suggest.suggest("CONS", suggest.opcode_names()) == ["const"]
