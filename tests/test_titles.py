# SPDX-License-Identifier: GPL-3.0-or-later

import time
import unittest

from bioscope.languages import matching_language
from bioscope.titles import clean_title, is_episode, is_generic


class Languages(unittest.TestCase):
    def test_matching(self) -> None:
        codes = ["de", "", "eng", "es-419"]
        self.assertEqual(matching_language(codes, ["en_US", "en", "C"]), 2)
        self.assertEqual(matching_language(codes, ["pl", "es"]), 3)
        self.assertEqual(matching_language(codes, ["pl", ""]), -1)
        self.assertEqual(matching_language([], ["en"]), -1)


class Titles(unittest.TestCase):
    def test_clean_title(self) -> None:
        for name, title in {
            "Show.Name.S01E02.The.Pilot.1080p.WEB-DL.x264-GROUP.mkv": "Show Name S01E02 The Pilot",
            "show.s1e2.mkv": "show S01E02",
            "Some.Movie.2019.2160p.UHD.BluRay.x265.mkv": "Some Movie (2019)",
            "Some Movie (2019).mp4": "Some Movie (2019)",
            "[Group] Title - 01 [1080p][A1B2C3D4].mkv": "Title - 01",
            "Big Buck Bunny.mkv": "Big Buck Bunny",
            "holiday_2024_beach.mov": "holiday 2024 beach",
            "2012.mkv": "2012",
            "1080p.mkv": "1080p",
            "Dr. Who vs. Them.mkv": "Dr. Who vs. Them",
            "1917.2019.1080p.mkv": "1917 (2019)",
            "1917.mp4": "1917",
            "2001.A.Space.Odyssey.1968.2160p.mkv": "2001 A Space Odyssey (1968)",
            "2001.mkv": "2001",
            "Arrival [2016] [1080p].mp4": "Arrival (2016)",
            "Se7en.1995.BluRay.mkv": "Se7en (1995)",
            "12.Angry.Men.1957.REMUX.mkv": "12 Angry Men (1957)",
            "Catch-22.1970.DVDRip.avi": "Catch-22 (1970)",
            "Blade.Runner.2049.2017.4K.mkv": "Blade Runner 2049 (2017)",
            "District.9.2009.H.264.m4v": "District 9 (2009)",
            "9.2009.x264.mp4": "9 (2009)",
            "The.Web.1947.mkv": "The Web (1947)",
            "Spider-Man.Across.the.Spider-Verse.2023.WEB-DL.mkv": "Spider-Man Across the Spider-Verse (2023)",
            "Alien.1979.BDRemux.1080p.mkv": "Alien (1979)",
            "Portrait.of.a.Lady.on.Fire.2019.10bit.mkv": "Portrait of a Lady on Fire (2019)",
            "Heat.1995.HEVC.mkv": "Heat (1995)",
            "Love & Mercy (2014) [BluRay].mkv": "Love & Mercy (2014)",
            "Up.2009.Blu-Ray.mkv": "Up (2009)",
            "The.Office.S2E3.Office.Olympics.720p.mkv": "The Office S02E03 Office Olympics",
            "Friends.1x02.The.One.mkv": "Friends S01E02 The One",
            "Dark_2x03_1080p.mkv": "Dark S02E03",
            "The Wire S1 E2.mp4": "The Wire S01E02",
            "Twin.Peaks.s01.e03.mkv": "Twin Peaks S01E03",
            "Star.Trek.S1E2E3.mkv": "Star Trek S01E02E03",
            "Star.Trek.S1E2-E3.mkv": "Star Trek S01E02-E03",
            "Futurama.S2E3-4.mkv": "Futurama S02E03-E04",
            "Lost.1x1x2.avi": "Lost S01E01E02",
            "Lost.S01E01.S01E02.mkv": "Lost S01E01 S01E02",
            "The_Bear_s3_e4.WEBRip.mkv": "The Bear S03E04",
            "Doctor.Who.S00E101.Christmas.Special.mkv": "Doctor Who S00E101 Christmas Special",
            "One.Piece.S21E123.HDTV.ts": "One Piece S21E123",
            "[Subs] 葬送のフリーレン - 01 [720p].mkv": "葬送のフリーレン - 01",
            "寄生虫.2019.1080p.mkv": "寄生虫 (2019)",
            "Солярис.1972.BDRip.avi": "Солярис (1972)",
            "한국_드라마_S1E9.mkv": "한국 드라마 S01E09",
            "مسلسل.S02E01.mkv": "مسلسل S02E01",
            "मेरा_वीडियो.mp4": "मेरा वीडियो",
            "Łódź_2023_夏.mov": "Łódź 2023 夏",
            "東京物語.1953.mkv": "東京物語 (1953)",
            "IMG_0123.MOV": "IMG 0123",
            "VID_20240512_120034.mp4": "VID 20240512 120034",
            "PXL_20240301_091510123.mp4": "PXL 20240301 091510123",
            "DSC_0482.AVI": "DSC 0482",
            "DJI_0001.MP4": "DJI 0001",
            "GOPR0123.MP4": "GOPR0123",
            "GX010042.MP4": "GX010042",
            "2024-06-05 13-00-04.mkv": "2024-06-05 13-00-04",
            "Concert.2023.07.16.mp4": "Concert 2023-07-16",
            "Screen_Recording_2022_01_15.mov": "Screen Recording 2022-01-15",
            "2025.10.31.Halloween.webm": "2025-10-31 Halloween",
            "Family trip 2024-09-11.mp4": "Family trip 2024-09-11",
            "Trip to St. Louis.mov": "Trip to St. Louis",
            "Dr. Strangelove (1964).mkv": "Dr. Strangelove (1964)",
            "Film.with spaces.2021.WEB-DL.mkv": "Film with spaces (2021)",
            "Big_Buck_Bunny.avi": "Big Buck Bunny",
            "Sintel.2010.480p.ogv": "Sintel (2010)",
            "A&B <test>.mp4": "A&B <test>",
            "Episode.001.mkv": "Episode 001",
            "Show.S01E01": "Show S01E01",
            "The.Matrix.1999": "The Matrix (1999)",
            "noextension": "noextension",
        }.items():
            with self.subTest(name):
                self.assertEqual(clean_title(name), title)

    def test_hostile_names_are_quick(self) -> None:
        start = time.monotonic()
        for part in (" ", "(", "[", " [a]"):
            clean_title(part * 20_000 + "x")
        self.assertLess(time.monotonic() - start, 0.5)

    def test_generic_titles(self) -> None:
        for title in ("Video 1", "video", "Track_02", ""):
            self.assertTrue(is_generic(title), title)
        for title in ("Videodrome", "Sintel", "1917", "2001"):
            self.assertFalse(is_generic(title), title)

    def test_episodes(self) -> None:
        self.assertTrue(is_episode("Show.S01E02.mkv"))
        self.assertTrue(is_episode("show_s01e02.mkv"))
        self.assertFalse(is_episode("Show 2.mkv"))


if __name__ == "__main__":
    unittest.main()
