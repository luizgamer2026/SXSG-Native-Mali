import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
LOADER = (ROOT / "nxnative/dm/host/loader.c").read_text(encoding="utf-8")


def function_body(source: str, signature: str) -> str:
    """Return one C function body, using brace depth rather than a fragile line range."""
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 0
    for pos in range(opening, len(source)):
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1:pos]
    raise AssertionError(f"unterminated function: {signature}")


class SxsgBuildProfileTests(unittest.TestCase):
    def test_all_four_build_ids_have_distinct_profiles(self):
        expected = {
            "cf18321e388fe490cdf35e548c70716f": "SXSG_BUILD_SONIC_100",
            "d91c67509c6aed8d949e33c6b1aee307": "SXSG_BUILD_SONIC_110",
            "29245e5bfa9bc355b168da16e9346b2a": "SXSG_BUILD_SHADOW_100",
            "c8cdbfd621a6b29b9ddfa452d2ca705e": "SXSG_BUILD_SHADOW_110",
        }
        for build_id, profile in expected.items():
            with self.subTest(build_id=build_id):
                self.assertRegex(
                    LOADER,
                    rf'if \(!strcmp\(build_id, "{build_id}"\)\) return {profile};',
                )


    def test_110_is_registered_in_the_game_version_profile(self):
        game_tsv = (ROOT / "nxnative/dm/games/01005EA01C0FC000/game.tsv").read_text(encoding="utf-8")
        self.assertIn(
            "build\tv1\t1.10\tmain=c8cdbfd621a6b29b9ddfa452d2ca705e",
            game_tsv,
        )
        self.assertIn("subsdk0=2f9e7f4ec017bb00e214af7c2fd70f4b", game_tsv)
        self.assertIn("sdk=311deab1f062b504f3d646a49ddcd4e8", game_tsv)


    def test_110_is_not_mistaken_for_a_complete_packaged_profile(self):
        game_tsv = (ROOT / "nxnative/dm/games/01005EA01C0FC000/game.tsv").read_text(encoding="utf-8")
        rows = [line.split("\\t") for line in game_tsv.splitlines() if line and not line.startswith("#")]
        package_versions = [row[1] for row in rows if row[0] == "package"]
        shader_versions = [row[1] for row in rows if row[0] == "shader_versions"]
        self.assertEqual(package_versions, ["v0"])
        self.assertEqual(shader_versions, ["v0"])
        self.assertNotIn("v1", package_versions)
        self.assertNotIn("v1", shader_versions)

    def test_unknown_builds_are_rejected_by_classifier(self):
        self.assertRegex(
            LOADER,
            r"(?s)static sxsg_build_profile sxsg_identify_build\(const char \*build_id\).*?return SXSG_BUILD_UNKNOWN;",
        )

    def test_all_gameplay_patches_fail_closed_for_unverified_110_builds(self):
        patch_signatures = (
            "void dm_game_fps_patch(int fps)",
            "void dm_game_render_patch(int width, int height)",
            "void dm_game_quality_patch(int preset)",
            "void dm_game_pad_layout_patch(int xbox)",
        )
        for signature in patch_signatures:
            body = function_body(LOADER, signature)
            with self.subTest(function=signature):
                self.assertIn("sxsg_identify_build(main->build_id)", body)
                self.assertIn("SXSG_BUILD_SHADOW_100", body)
                self.assertIn("SXSG_BUILD_SONIC_100", body)
                self.assertNotIn("SXSG_BUILD_SHADOW_110", body)
                self.assertNotIn("SXSG_BUILD_SONIC_110", body)

    def test_quality_patch_uses_central_profile(self):
        quality = function_body(LOADER, "void dm_game_quality_patch(int preset)")
        self.assertIn("sxsg_identify_build(main->build_id)", quality)
        self.assertNotIn("!strcmp(main->build_id", quality)


if __name__ == "__main__":
    unittest.main()
