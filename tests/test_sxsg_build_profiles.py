import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
LOADER = (ROOT / "nxnative/dm/host/loader.c").read_text(encoding="utf-8")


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

    def test_unverified_110_builds_are_not_enabled_for_legacy_patches(self):
        self.assertIn("profile == SXSG_BUILD_SHADOW_100", LOADER)
        self.assertIn("profile == SXSG_BUILD_SONIC_100", LOADER)
        self.assertNotIn("3aeba262cc1d26d3d54d77d0fd759359", LOADER)

    def test_quality_patch_uses_central_profile_and_only_100_is_enabled(self):
        start = LOADER.index("void dm_game_quality_patch")
        end = LOADER.index("\nvoid ", start + 1)
        quality = LOADER[start:end]
        self.assertIn("sxsg_identify_build(main->build_id)", quality)
        self.assertIn("profile == SXSG_BUILD_SHADOW_100", quality)
        self.assertIn("profile == SXSG_BUILD_SONIC_100", quality)
        self.assertNotIn("!strcmp(main->build_id", quality)

    def test_unknown_builds_are_rejected_by_classifier(self):
        self.assertRegex(
            LOADER,
            r"(?s)static sxsg_build_profile sxsg_identify_build\(const char \*build_id\).*?return SXSG_BUILD_UNKNOWN;",
        )


if __name__ == "__main__":
    unittest.main()
