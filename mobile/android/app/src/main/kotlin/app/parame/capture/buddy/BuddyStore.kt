package app.parame.capture.buddy

import android.content.Context
import java.time.LocalDate
import kotlin.random.Random

enum class BuddyProp(val id: String, val label: String, val tag: String) {
    NONE("none", "Plain", "CLR"),
    COFFEE("coffee", "Coffee", "COF"),
    SUNGLASSES("shades", "Shades", "SHD"),
    PARTY_HAT("party", "Party", "PTY"),
    SLEEP("sleep", "Nap", "ZZZ"),
    DANCE("dance", "Dance", "BOP"),
}

enum class BuddyReaction(val label: String, val quip: String) {
    IDLE("Ready", "Poke my cheek, tap my forehead, or hold the mic."),
    BLUSH("Blush", "Hey! Watch the cheekbones—I just rendered those."),
    DIZZY("Dizzy", "Whoa—my Gaussian splats are spinning!"),
    HAPPY("Happy", "Okay, I admit that feels awesome."),
    GRUMPY("Grumpy", "Don't pull the ears, I'm calibrated to 48mm!"),
    SNEEZE("Achoo", "Achoo! Dust mote in the warm atelier."),
    SHATTER("Reforming", "Shaken, not deleted. Pulling splats back together…"),
    HYPER("Hyper", "Espresso acquired. Rendering at 120 FPS in my head!"),
    COOL("Cool", "Unbothered. Moisturized. Geometrically leveled."),
    PARTY("Party", "Confetti deployed! Happy twin-day!"),
    SLEEPY("Sleeping", "Zzz… dream training checkpoint 500…"),
    DANCING("Vibing", "Drop a beat and watch the blendshapes groove!"),
}

data class BuddyStats(
    val streakDays: Int,
    val totalInteractions: Int,
    val bestBrowHop: Int,
    val bestNoLaughMs: Long,
    val bestSplatPop: Int,
    val unlockedBadges: List<String>,
)

/**
 * Pure streak & badge calculation logic (100% JVM unit-testable, zero Android Context required).
 */
object BuddyProgression {
    fun computeNextStreak(lastDayIso: String?, todayIso: String, currentStreak: Int): Int {
        if (lastDayIso == todayIso) return currentStreak.coerceAtLeast(1)
        if (lastDayIso.isNullOrBlank()) return 1
        val yesterday = runCatching { LocalDate.parse(todayIso).minusDays(1).toString() }.getOrNull()
        return if (lastDayIso == yesterday) currentStreak.coerceAtLeast(1) + 1 else 1
    }

    fun computeBadges(
        streakDays: Int,
        interactions: Int,
        bestBrowHop: Int,
        bestNoLaughMs: Long,
        bestSplatPop: Int,
    ): List<String> {
        val badges = mutableListOf<String>()
        if (interactions >= 1) badges.add("First Poke")
        if (interactions >= 25) badges.add("Best Twin")
        if (streakDays >= 3) badges.add("3-Day Streak")
        if (streakDays >= 7) badges.add("Weekly Habit")
        if (bestBrowHop >= 10) badges.add("Brow Athlete")
        if (bestNoLaughMs >= 15_000L) badges.add("Poker Face")
        if (bestSplatPop >= 20) badges.add("Splat Champion")
        return badges
    }

    val OFFLINE_QUIPS: List<String> = listOf(
        "My hair matting passed QA. Yours looks pretty sharp too.",
        "Airplane mode? Perfect. Zero cloud bills, 100% vibes.",
        "I remember zero secrets—unless you pair me with the web vault.",
        "Fun fact: I blink automatically so I don't creep you out.",
        "Try Helium mode and say 'I am a serious 3D architect.'",
        "Shaking the phone temporarily turns me into modern art.",
        "Give me coffee and I'll do 52 blendshapes before breakfast.",
        "No login, no server, just pure Gaussian friendship.",
    )

    val TRY_NOT_TO_LAUGH_JOKES: List<String> = listOf(
        "Why did the 3D mesh break up? Zero depth.",
        "My selfie camera says I'm 'S+'. My mom agrees.",
        "I tried winking with both eyes. Turns out that's blinking.",
        "Why was the Gaussian splat calm? It stayed centered.",
        "Me at 2 AM: 'One tiny shader tweak.' Sun rises.",
        "I asked my twin for advice. It just repeated me in helium.",
        "Don't smile! Seriously, your zygomaticus is twitching.",
        "Warning: smirking lowers your street cred by 500 splats.",
    )

    fun replyOffline(userMessage: String, rng: Random = Random.Default): String {
        val m = userMessage.trim().lowercase()
        return when {
            m.contains("hello") || m.contains("hi") || m.contains("hey") ->
                "Hey! Good to see the real you. Want to try Robot voice or a quick game?"
            m.contains("joke") || m.contains("laugh") ->
                TRY_NOT_TO_LAUGH_JOKES[rng.nextInt(TRY_NOT_TO_LAUGH_JOKES.size)]
            m.contains("coffee") ->
                "Always yes to coffee. Tap the COF prop and watch me buzz!"
            m.contains("offline") || m.contains("internet") ->
                "Completely offline in your pocket. Cloud only adds relighting & long-term memory."
            else ->
                OFFLINE_QUIPS[rng.nextInt(OFFLINE_QUIPS.size)]
        }
    }
}

class BuddyStore(context: Context) {
    private val prefs = context.getSharedPreferences("parame_buddy", Context.MODE_PRIVATE)

    fun checkInAndLoad(): BuddyStats {
        val today = LocalDate.now().toString()
        val last = prefs.getString("last_day", null)
        val cur = prefs.getInt("streak_days", 0)
        val next = BuddyProgression.computeNextStreak(last, today, cur)
        prefs.edit().putString("last_day", today).putInt("streak_days", next).apply()
        return load()
    }

    fun recordInteraction(): BuddyStats {
        val next = prefs.getInt("interactions", 0) + 1
        prefs.edit().putInt("interactions", next).apply()
        return load()
    }

    fun recordBrowHop(score: Int) {
        if (score > prefs.getInt("best_brow_hop", 0)) {
            prefs.edit().putInt("best_brow_hop", score).apply()
        }
    }

    fun recordNoLaughMs(ms: Long) {
        if (ms > prefs.getLong("best_no_laugh_ms", 0L)) {
            prefs.edit().putLong("best_no_laugh_ms", ms).apply()
        }
    }

    fun recordSplatPop(score: Int) {
        if (score > prefs.getInt("best_splat_pop", 0)) {
            prefs.edit().putInt("best_splat_pop", score).apply()
        }
    }

    fun load(): BuddyStats {
        val streak = prefs.getInt("streak_days", 1).coerceAtLeast(1)
        val inter = prefs.getInt("interactions", 0)
        val brow = prefs.getInt("best_brow_hop", 0)
        val laugh = prefs.getLong("best_no_laugh_ms", 0L)
        val pop = prefs.getInt("best_splat_pop", 0)
        return BuddyStats(
            streakDays = streak,
            totalInteractions = inter,
            bestBrowHop = brow,
            bestNoLaughMs = laugh,
            bestSplatPop = pop,
            unlockedBadges = BuddyProgression.computeBadges(streak, inter, brow, laugh, pop),
        )
    }
}
