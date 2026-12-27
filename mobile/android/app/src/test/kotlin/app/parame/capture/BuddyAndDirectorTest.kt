package app.parame.capture

import app.parame.capture.buddy.BuddyProgression
import app.parame.capture.buddy.VoiceFxPreset
import app.parame.capture.buddy.VoiceFxProcessor
import app.parame.capture.capture.ScanMediaExporter
import app.parame.capture.studio.DirectorRig
import app.parame.capture.studio.DirectorRigEngine
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class BuddyAndDirectorTest {
    private fun sineWave(sampleRate: Int, freqHz: Double, durationMs: Int): ShortArray {
        val n = sampleRate * durationMs / 1000
        return ShortArray(n) { i ->
            (sin(2.0 * PI * freqHz * i / sampleRate) * 14_000.0).toInt().toShort()
        }
    }

    @Test
    fun voiceFxPresetsProduceExpectedDurationsAndSafeAmplitudes() {
        val sr = 24_000
        val src = sineWave(sr, 440.0, 200)

        val orig = VoiceFxProcessor.process(src, sr, VoiceFxPreset.ORIGINAL)
        val helium = VoiceFxProcessor.process(src, sr, VoiceFxPreset.HELIUM)
        val trailer = VoiceFxProcessor.process(src, sr, VoiceFxPreset.TRAILER)
        val robot = VoiceFxProcessor.process(src, sr, VoiceFxPreset.ROBOT)
        val holo = VoiceFxProcessor.process(src, sr, VoiceFxPreset.HOLOGRAM)

        assertEquals(src.size, orig.size)
        assertTrue("Helium must be shorter/higher-pitched", helium.size < src.size)
        assertTrue("Trailer must be longer/lower-pitched", trailer.size > src.size)
        assertEquals(src.size, robot.size)
        assertTrue("Hologram must include echo tail", holo.size > src.size)

        val env = VoiceFxProcessor.computeLipEnvelope(orig, sr, fps = 30)
        assertTrue(env.isNotEmpty())
        assertTrue(env.all { it in 0f..1f })

        val wav = VoiceFxProcessor.wrapWav(orig, sr)
        val (parsedSr, parsedPcm) = VoiceFxProcessor.readWavPcm16(wav)
        assertEquals(sr, parsedSr)
        assertEquals(orig.size, parsedPcm.size)
    }

    @Test
    fun buddyStreakAndBadgesLogic() {
        assertEquals(1, BuddyProgression.computeNextStreak(null, "2026-12-26", 0))
        assertEquals(5, BuddyProgression.computeNextStreak("2026-12-26", "2026-12-26", 5))
        assertEquals(6, BuddyProgression.computeNextStreak("2026-12-25", "2026-12-26", 5))
        assertEquals(1, BuddyProgression.computeNextStreak("2026-12-20", "2026-12-26", 5))

        val badges = BuddyProgression.computeBadges(
            streakDays = 7,
            interactions = 30,
            bestBrowHop = 12,
            bestNoLaughMs = 20_000L,
            bestSplatPop = 25,
        )
        assertTrue(badges.contains("First Poke"))
        assertTrue(badges.contains("Weekly Habit"))
        assertTrue(badges.contains("Brow Athlete"))
        assertTrue(badges.contains("Poker Face"))
        assertTrue(badges.contains("Splat Champion"))

        assertTrue(BuddyProgression.replyOffline("tell me a joke").isNotBlank())
    }

    @Test
    fun directorModeRigsGenerateSmoothBoundedKeyframes() {
        DirectorRig.entries.forEach { rig ->
            val board = DirectorRigEngine.generateStoryboard(rig, frameCount = 30)
            assertEquals(30, board.size)
            assertEquals(0f, board.first().tNorm, 0.001f)
            assertEquals(1f, board.last().tNorm, 0.001f)
            assertTrue(board.all { it.distanceMeters > 0.5f && it.fovDeg in 20f..80f })
            assertTrue(
                board.all {
                    val zoom = DirectorRigEngine.computeDirectorZoom(it.distanceMeters, it.fovDeg)
                    zoom in 0.65f..2.20f
                },
            )
        }
        assertEquals(4, DirectorRigEngine.STARTER_BACKDROPS.size)
        assertEquals(
            "director_dolly_zoom_monsoon_studio.mp4",
            DirectorRigEngine.directorOutputFileName(DirectorRig.DOLLY_ZOOM, "Monsoon Studio"),
        )
        assertEquals(0, DirectorRigEngine.clampBackdropIndex(-5))
        assertEquals(3, DirectorRigEngine.clampBackdropIndex(99))
        val json = DirectorRigEngine.directorStoryboardJson(
            scanId = "scan\"1",
            rig = DirectorRig.ORBIT,
            backdropLabel = "Warm Atelier",
            keyframes = DirectorRigEngine.generateStoryboard(DirectorRig.ORBIT, frameCount = 3),
        )
        assertTrue(json.contains("\"scan_id\": \"scan\\\"1\""))
        assertTrue(json.contains("\"rig\": \"ORBIT\""))
        assertTrue(json.contains("\"yaw_deg\": 360.0"))
    }

    @Test
    fun creatorPackFiltersAndDeduplicatesExpectedAssets() {
        val entries = ScanMediaExporter.creatorPackEntryNames(
            listOf(
                "scan.ply",
                "scan.splat",
                "scan.ply",
                "card.html",
                "proof.c2pa.json",
                "stickers_pack.zip",
                "reel_natural.mp4",
                "director_storyboard.json",
                "temp.tmp",
                "raw_debug.log",
            ),
        )
        assertEquals(
            listOf(
                "card.html",
                "director_storyboard.json",
                "proof.c2pa.json",
                "reel_natural.mp4",
                "scan.ply",
                "scan.splat",
                "stickers_pack.zip",
            ),
            entries,
        )
    }
}
