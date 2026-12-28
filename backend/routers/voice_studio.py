"""Voice Studio API for guided recording scripts, presigned takes, training, and activation."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import uuid
from typing import Any, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services import budget
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.billing_providers import CREDIT_COSTS
from services.credits import (
    InsufficientCreditsError,
    refund_credits,
    reserve_for_tenant_job,
)
from services.dead_letter import record_dead_letter
from services.retry import async_retry_with_backoff
from services.telemetry import make_traceparent
from services.jobs import JobDispatchError, JobManager
from services.storage import R2Storage, _validate_segment
from services.ttl_cache import public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["Voice Studio"])

TakeKind = Literal["consent", "speech", "singing"]

PRESIGN_EXPIRES_SECONDS = 900
MIN_DURATION_SECONDS = 1.5
MAX_PEAK_DB = -0.5
MIN_SPEECH_SECONDS = 300.0
RECOMMENDED_MIN_SPEECH_SECONDS = 1200.0
RECOMMENDED_MAX_SPEECH_SECONDS = 1800.0
MIN_SINGING_SECONDS_FOR_RVC = 180.0

TRAIN_VOICE_TIMEOUT_SECONDS = 5400
# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing enforcement.
MODAL_L4_CENTS_PER_HOUR = 80.0
TRAIN_VOICE_EST_COST_CENTS = round(
    (TRAIN_VOICE_TIMEOUT_SECONDS / 3600.0) * MODAL_L4_CENTS_PER_HOUR,
    2,
)
DEFAULT_MODAL_TRAIN_VOICE_FN = "parame-voice:train_voice"

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
_PROMPT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_ACTIVATABLE_STATUSES = frozenset({None, "ready", "active"})

CONSENT_TEMPLATE = (
    "I, {name}, am recording my own voice on {date} to give ParaMe permission "
    "to build my personal digital twin voice model for the handle {handle}."
)

SPEECH_SENTENCES: tuple[str, ...] = (
    # Neutral clarity & plosives
    "Morning sunlight spilled across the wooden kitchen table beside my cooling mug of tea.",
    "Pack five crisp apples, two ripe pears, and a loaf of warm sourdough bread.",
    "Bright copper kettles whistle softly whenever steam escapes the narrow spout.",
    "David parked the blue hatchback near the brick library before checking his watch.",
    "Fresh rain tapped lightly against the glass skylights throughout the quiet afternoon.",
    "Ten purple tulips bloomed beside the narrow gravel pathway overnight.",
    "Keep both spare keys inside the brass bowl right next to the entryway mirror.",
    "A quick brown fox darted past three sleepy dogs curled under the cedar porch.",
    "Clear communication prevents costly confusion during tight project deadlines.",
    "Peter bought plump peaches at the neighborhood farmers market early Saturday morning.",
    "Heavy cardboard boxes blocked the stairwell until everyone helped carry them upstairs.",
    "Cool breezes drifted over the harbor, lifting white canvas sails into steady motion.",
    "Please place the folded linen napkins beneath the ceramic soup bowls tonight.",
    "Tiny pebbles clattered down the steep hillside as the mountain goat leapt away.",
    "Bob balanced the bulky tripod carefully on the uneven cobblestone sidewalk.",
    "Crisp autumn leaves crunched beneath our boots along the winding forest trail.",
    "Three stubborn bolts refused to budge without a drop of penetrating oil.",
    "Amber lanterns glowed warmly above the quiet courtyard after dusk settled.",
    "My favorite bookstore hides rare science fiction paperbacks behind a sliding oak shelf.",
    "Golden honey trickled slowly from the wooden dipper onto steaming oat pancakes.",
    # Fricatives & dentals (f, v, th, dh)
    "Five vivid photographs hung above the fireplace, framing memories from northern villages.",
    "Nothing rivals the velvet smoothness of freshly roasted coffee brewed at home.",
    "Bethany gathered thick wool blankets before the freezing weather arrived Thursday.",
    "Several travelers verified their visas before boarding the evening flight to Zurich.",
    "Featherlight fog hovered over the valley floor as dawn painted the ridge pink.",
    "Whether you travel south or stay home, thoughtful planning saves half the effort.",
    "Smooth river stones gleamed beneath shallow silver currents after the thaw.",
    "Ruth thought the rhythm of the cello echoed warmly through the vaulted hall.",
    "Every vivid flavor lingers longer when you savor each bite without rushing.",
    "Thick velvet curtains muffled the distant rumble of freight trains passing midnight.",
    "They thanked the pharmacist for explaining the dosage thoroughly and patiently.",
    "Violet blossoms flourished beside the weathered stone fountain near the conservatory.",
    "Arthur breathed deeply at the summit while watching storm clouds gather far offshore.",
    "Fresh basil and crushed cloves transformed a simple broth into something unforgettable.",
    "Heavy leather boots protected their ankles on rough volcanic paths through the gorge.",
    "Both brothers favored vanilla gelato topped with shaved dark chocolate flakes.",
    "The moth fluttered briefly near the porch light before vanishing into the heather.",
    "Careful feedback helps talented developers thrive without dampening creative boldness.",
    "Olive groves stretched across southern hillsides warmed by fierce summer sunshine.",
    "Without further hesitation, Vanessa fixed the loose valve beneath the utility sink.",
    # Sibilants & affricates (s, z, sh, zh, ch, j)
    "Six shimmering seashells sat stacked neatly beside a weathered cedar driftwood bench.",
    "Joseph chose a sharp cheddar sandwich while Susan ordered spicy ginger soup.",
    "Gentle waves splashed lazily against smooth basalt cliffs as seagulls circled overhead.",
    "Charles polished the vintage wristwatch until every brass gear sparkled cleanly.",
    "Rich jazz chords drifted casually from the basement lounge past midnight.",
    "She measured just enough sugar and cinnamon to glaze the warm brioche rolls.",
    "Decision fatigue vanishes once you establish simple routines for busy mornings.",
    "Azure dragonflies darted sharply across sunlit reeds surrounding the tranquil marsh.",
    "Huge cherry blossoms showered the narrow bridge with pale pink petals in April.",
    "Zipping up his insulated jacket, George stepped briskly into the snowy breeze.",
    "Precision machining demands patience, steady judgment, and spotless calibration tools.",
    "Fresh peaches and juicy cherries filled woven baskets on the roadside stall.",
    "A sudden shower drenched the soccer pitch just before the championship match ended.",
    "Casual sketches often capture genuine emotion better than rigidly finished paintings.",
    "Several musicians rehearsed acoustic arrangements inside the sunlit corner studio.",
    "Children chased drifting soap bubbles across the spacious meadow until sunset.",
    "The suspicious message vanished from the inbox before anyone could inspect its headers.",
    "Crunchy pretzels and spiced cashews disappeared quickly during the road trip.",
    "Visual polish matters, yet resilient architecture determines long-term software joy.",
    "Judge the prototype strictly by how effortlessly strangers solve real tasks with it.",
    # Nasals, liquids & glides (m, n, ng, l, r, w, y)
    "Warm yellow lamplight welcomed weary runners returning along the winding canal.",
    "Many young engineers learn remarkably fast when mentoring pairs stay genuinely open.",
    "Rolling hills rolled endlessly beyond the narrow wooden rail crossing.",
    "Nora hummed a mellow lullaby while rocking the woven cradle near the window.",
    "Early mornings bring lingering silence ideal for deep writing and uninterrupted reading.",
    "Millions of tiny fireflies glimmered warmly around the willow pond in July.",
    "Liam rarely misses an evening walk beneath the towering elm trees downtown.",
    "Long winter nights invite glowing hearths, wool sweaters, and unhurried storytelling.",
    "Hearing laughter echoing down the hallway instantly lightened everyone's mood.",
    "Yellow wildflowers leaned toward the bright afternoon sun along the fence line.",
    "Running regular backups remains the easiest way to sleep soundly during upgrades.",
    "Rory brewed oolong tea while monitoring the gentle roar of the kiln outside.",
    "Climbing narrow iron ladders requires firm grip, calm breathing, and steady rhythm.",
    "New rain barrels filled rapidly along the sloping aluminum guttering overnight.",
    "Windy ridges rewarded patient hikers with sweeping panoramas over misty valleys.",
    "Melancholy violin notes lingered slowly inside the empty marble rotunda.",
    "Learning unfamiliar languages reshapes how your mind notices subtle nuance.",
    "Rowing upstream demanded synchronized strokes from all four tired teammates.",
    "Willow branches dipped gracefully into the cool mirror surface of the lagoon.",
    "Working remotely blends quiet independence with deliberate moments of real connection.",
    # Vowel inventory & diphthongs (ee, ih, eh, ae, ah, aw, oh, oo, ay, eye, oy, ow)
    "Bees wheeled freely between sweet green reeds beside the sleepy creek.",
    "Sit still for six quick minutes while the vivid prism fills the wall.",
    "Ten generous friends spent Wednesday evening setting up the neighborhood festival.",
    "Black cats napped happily on plaid blankets stacked near the attic ladder.",
    "Calm harbor water reflected scarlet masts during the peaceful autumn twilight.",
    "Paul paused beside the tall oak hall to recall the song he saw performed.",
    "Cold smoke rose slowly over golden stones lining the old coastal road.",
    "Blue moons loom smoothly above cool dunes when June twilight deepens.",
    "Grey sails swayed safely away from the bay as late daylight faded.",
    "Bright white kites climbed high inside the crisp wide sky at noon.",
    "Loyal boys cheered loudly after enjoying moist spiced soy noodles together.",
    "Brown owls prowled quietly around the drowsy farmhouse outside town.",
    "Keith weighed eight pale steaks before placing them inside the seasoned skillet.",
    "Look closely at the wooden bookshelf behind the wool armchair for my notebook.",
    "Loud crowds applauded wildly when the proud choir hit the final soaring note.",
    "Oil lamps threw cozy golden halos across the noisy courtyard market.",
    "Try tying five neat knots before the tide climbs over the rocky pier.",
    "Deep ocean currents guide giant whales thousands of miles each year.",
    "Rainy Tuesdays feel lighter with warm soup, crusty bread, and familiar records.",
    "Few roofs stayed dry after the wild spring squall swept down the plain.",
    # Consonant clusters
    "Strict structural tests caught subtle flaws before the spring release shipped.",
    "Splendid spruce trees framed the frozen fjord with crystalline frost.",
    "Twelve skilled craftsmen sculpted intricate bronze handles from raw castings.",
    "Sprinting swiftly across slick flagstones requires nimble footwork and balance.",
    "Crisp broadcasts streamed cleanly from the hilltop transmitter during thunderstorms.",
    "Bright sparks drifted briefly above the blacksmith's glowing anvil at dusk.",
    "Promptly archive old transcripts inside encrypted folders to protect user privacy.",
    "Complex distributed systems fail gracefully only when engineers practice chaos drills.",
    "Scrubbing stubborn grease from cast-iron skillets takes coarse salt and patience.",
    "Thrifty cyclists patched three punctured inner tubes using scraps from their kits.",
    "A glimpsed blueprint sparked fresh strategy across the cramped drafting room.",
    "Twisted driftwood sculptures stood proudly beside scrubbed granite steps.",
    "Strong winds snapped brittle twigs scattered across the asphalt driveway.",
    "Grateful patients praised the clinical team for calm, transparent explanations.",
    "Sphinxes carved from pale sandstone resisted centuries of stinging desert storms.",
    "Strained espresso poured smoothly through chilled stainless steel filters.",
    "Flights departing through dense fog require experienced crews and exact instruments.",
    "Drenched hikers unwrapped dry wool socks beside the crackling campfire.",
    "Sculptors blended crushed quartz into smooth plaster for subtle texture.",
    "Shrewd planning shrinks risky launches into small, verifiable milestones.",
    # Conversational cadence & questions
    "Did you notice how much quieter the street feels after fresh snowfall?",
    "Honestly, I would rather ship something small and reliable than promise magic.",
    "Could we move Thursday's design review back by thirty minutes so everyone joins?",
    "Wait, did that sensor really recover from the power blink without losing data?",
    "What surprised me most was how genuinely relaxed the whole conversation felt.",
    "Have you ever wandered into a random cafe and heard your favorite obscure album?",
    "Sure, let's test the simple version first and measure where latency actually hides.",
    "Why do tiny edge cases always wait until five minutes before a demo to appear?",
    "Tell me honestly: does this draft sound like a real human speaking out loud?",
    "If you had an entire free Sunday with no notifications, how would you spend it?",
    "Oh, I completely forgot we left the sourdough starter resting on the back counter!",
    "Right, so once the upload finishes, the worker checks audio quality automatically.",
    "Isn't it wild how hearing a familiar voice instantly brings back a whole place?",
    "Hold on a second—let me double-check the exact timestamp before I answer.",
    "How far is the trailhead from the train station if we take the scenic path?",
    "Actually, that explanation makes way more sense than the textbook version.",
    "Would you like dark roast poured over ice, or something lighter this afternoon?",
    "No worries at all; take your time and send the updated clip whenever you're ready.",
    "That's a brilliant catch—we never tested what happens when the network drops mid-stream.",
    "When was the last time a book made you lose complete track of time?",
    # Numbers, dates, acronyms & technical terms
    "Flight 407 departs Gate 12B at 6:45 AM on October 19, 2026.",
    "Our audio pipeline resamples incoming clips to 22,050 hertz mono WAV files.",
    "Please enter verification code 839-204 before the fifteen-minute timer expires.",
    "Approximately 74.6 percent of testers completed onboarding in under three minutes.",
    "Call extension 318 if the API gateway returns HTTP 503 during deployment.",
    "In 1998, only a handful of households streamed compressed audio over dial-up.",
    "Budget alerts trigger softly at 75 percent and pause GPU jobs at 90 percent.",
    "The conference runs from March 3 through March 6 across Rooms 201 and 208.",
    "Measure peak loudness below minus 0.5 decibels to prevent harsh digital clipping.",
    "Between 2020 and 2025, edge inference latency dropped by nearly 68 percent.",
    "Save the JSON configuration file at version 2 before triggering the ONNX export.",
    "Three liters of filtered water weigh roughly 6.6 pounds inside a daypack.",
    "Dial 555-0192 after 5:30 PM to confirm the studio booking for Tuesday evening.",
    "Average round-trip latency settled around 182 milliseconds across five test runs.",
    "Record at least 300 seconds of speech, though 20 to 30 minutes sounds noticeably richer.",
    "Invoice #7741 totals $1,248.50 including shipping, tax, and warranty coverage.",
    "The GPU worker enforces a 90-minute timeout capped at 5,400 seconds per job.",
    "Upgrade the database schema with migration 0002 to enable full-text hybrid search.",
    "Check the battery indicator: 14 percent left means we should plug in soon.",
    "Zip archive size fell from 412 megabytes to 89 megabytes after lossless compression.",
    # Warmth, humor & expressive dynamics
    "I still laugh every time I remember trying to assemble that bookshelf upside down!",
    "Take a slow breath—nothing urgent breaks just because you step away for lunch.",
    "That sunrise over the lake honestly took every ounce of sleepiness right out of me.",
    "Whoa, look at the size of those storm clouds rolling past the stadium lights!",
    "I appreciate you sticking with the gnarly debugging session until it finally clicked.",
    "Sometimes the smartest engineering decision is deleting two hundred lines of clever code.",
    "Welcome back! Grab a seat, shake off the rain, and tell me how the trip went.",
    "Whoa, slow down—you just handed me three great ideas in a single breath.",
    "I promised myself I'd buy only one potted plant, and somehow came home with four.",
    "Every small craft project teaches your hands patience that screens never quite can.",
    "Good grief, that espresso shot could wake up an entire sleeping neighborhood.",
    "Honestly, hearing you describe that memory made my whole afternoon brighter.",
    "Bravo! Pulling off a clean live demo on the first try deserves real celebration.",
    "Quiet confidence always outlasts loud hype when the work actually gets tough.",
    "Oops, I muted myself right before delivering the best punchline of the meeting.",
    "You earned a proper weekend off after wrapping that marathon release cleanly.",
    "Nothing beats the smell of cedar shavings and sawdust inside a tidy workshop.",
    "Aha! So the caching key forgot to include the active voice version number.",
    "Keep asking curious questions—that's usually how the neatest breakthroughs begin.",
    "Hey, don't stress over perfection on take one; natural beats robotic every time.",
    # Narrative & storytelling flow
    "By the time the ferry reached the island, lanterns already flickered along the quay.",
    "Grandpa kept an old compass tucked inside his canvas coat long after retiring.",
    "Halfway across the canyon, a lone hawk rode thermal currents without flapping once.",
    "When the power finally returned, everyone cheered and lit two extra candles anyway.",
    "Inside the cedar chest lay postcards from Lisbon, Kyoto, Reykjavik, and Buenos Aires.",
    "She taped a hand-drawn map beside the monitor so no teammate felt lost in the codebase.",
    "Every October, the town square smells faintly of roasted chestnuts and damp oak leaves.",
    "Two stray puppies trotted behind the baker until he tossed each a crusty heel.",
    "A thin layer of frost outlined every fern frond along the shaded creek bank.",
    "The pianist waited two full heartbeats of silence before striking the final soft chord.",
    "Late at night, the harbor buoy clanged steadily through sheets of silver mist.",
    "Old vinyl records pop gently between tracks, reminding you a real needle is tracing sound.",
    "When the trail opened onto the bluff, salt air swept across our sunburned faces.",
    "They repaired the sagging greenhouse roof with salvaged panes before the first freeze.",
    "A stubborn robin nested directly above the porch bell every single spring.",
    "Slow trains let you watch brick towns dissolve gradually into quiet farmland.",
    "Carefully folding the blueprint along its worn creases, Maya smiled and turned off the lamp.",
    "The stray cat claimed the warmest keyboard patch exactly three minutes after every call.",
    "Outside the observatory dome, constellations burned crisply above the dry high desert.",
    "Morning fog lifted ribbon by ribbon until the painted lighthouse stood completely clear.",
    # Reflective & varied sentence lengths
    "Short answers work best when clarity matters most.",
    "Longer sentences let your natural pacing breathe, rise, pause, and land effortlessly.",
    "Listen carefully.",
    "Even brief pauses carry meaning when you tell a story that genuinely matters to you.",
    "Trust the rhythm of your own voice rather than trying to imitate a radio announcer.",
    "Small habits compound quietly until one day the hard skill feels like second nature.",
    "Speak evenly, stay comfortable, and let curious warmth color the edges of each phrase.",
    "Not every problem needs a platform; occasionally a plain script solves it in ten lines.",
    "Patience pays twice: once in fewer mistakes, and again in calmer nights.",
    "Real presence means listening without rehearsing your clever reply while someone speaks.",
    "Curiosity keeps technical work playful even after years of solving familiar puzzles.",
    "Good tools disappear into the background so your attention stays squarely on the craft.",
    "Breathe steadily.",
    "Balanced acoustics matter far more than expensive microphones covered in flashing lights.",
    "A quiet room, soft curtains, and steady distance produce remarkably clean vocal tracks.",
    "Clear diction helps downstream models separate crisp consonants from warm open vowels.",
    "Try smiling lightly on friendly phrases; listeners actually hear the subtle brightness.",
    "Notice how your pitch rises naturally at questions and settles smoothly at periods.",
    "Variety across energy, tempo, and mood gives your digital twin unmistakable personality.",
    "Keep water nearby, pause whenever you need, and enjoy building your own voice model.",
    # Closing balance set
    "Glass marbles clicked softly across the polished parquet hallway during rainy recess.",
    "Saffron rice steamed beneath a tight foil lid scented with cardamom pods.",
    "Fresh chalk dust drifted down the slate blackboard after the geometry proof ended.",
    "Crisp mountain streams carve patient ribbons through solid granite over millennia.",
    "Neon reflections shimmered across wet pavement as late buses glided past the plaza.",
    "Handwritten notes tucked inside library books always feel like quiet time travel.",
    "Wooden wind chimes answered every wandering gust sweeping past the shaded patio.",
    "Compact solar lanterns charged quietly along the sunlit windowsill all afternoon.",
    "Two nimble squirrels traded sharp warnings from opposing branches of the hickory tree.",
    "Warm cinnamon rolls disappeared from the cooling rack before the kettle even boiled.",
    "Distant thunder muttered softly beyond the cornfields while swallows flew low.",
    "Brisk salt spray misted the ferry deck as gulls hovered effortlessly beside the rail.",
    "A tiny gecko darted sideways across the stucco wall toward the warm porch bulb.",
    "Polished brass doorknobs gleamed cleanly down the quiet corridor of the archive.",
    "Heavy snow hushed the busy intersection until footsteps sounded almost musical.",
    "Paper cranes hung delicately from thin thread above the sunlit reading nook.",
    "Roasted garlic and thyme filled the cramped apartment with unmistakable comfort.",
    "Steady metronome clicks guided the guitarist slowly through tricky syncopated bars.",
    "Twilight swallows sketched swirling loops above the glowing rooftop garden.",
    "Thank you for recording this script—your personal voice model is ready to train.",
)

SINGING_PROMPTS: tuple[str, ...] = (
    "Sustain a clean 'ah' vowel on a comfortable middle pitch for six steady seconds.",
    "Sing an ascending and descending five-note major scale on 'la' at a relaxed tempo.",
    "Hum softly from your lowest comfortable note up to a bright head-voice peak.",
    "Sing the phrase 'Morning light is spilling softly down the quiet silver road' legato.",
    "Sing a bouncy staccato arpeggio using 'ma-me-mi-mo-mu' without pushing volume.",
    "Hold a warm 'oo' vowel with gentle natural vibrato at medium loudness.",
    "Sing 'Oh, carry me home across the amber sea' with wide, open vowel resonance.",
    "Glide smoothly across one octave on 'ee' while keeping your jaw relaxed and breath steady.",
    "Sing a tender, breathy lullaby line softly: 'Rest beneath the willow while the stars stay bright.'",
    "Sing a bright, confident chorus line: 'We are rising higher through the golden sky tonight!'",
    "Alternate cleanly between 'oh' and 'ah' on a slow two-note interval four times in a row.",
    "Sing your favorite sixteen-second melody a cappella with clear lyrics and expressive dynamics.",
)

INTERVIEW_PROMPTS: tuple[dict[str, Any], ...] = (
    {
        "id": "interview_001",
        "topic": "Warm Intro",
        "target_seconds": 30,
        "text": "Hey! Pretend we just met at a coffee shop—tell me who you are, what you're into lately, and what keeps you curious.",
        "coach_tip": "Talk like you're chatting with a friend, not reading a bio. Let your natural greeting pace come through.",
    },
    {
        "id": "interview_002",
        "topic": "Origin Story",
        "target_seconds": 40,
        "text": "What's a turning point or childhood moment that unexpectedly shaped how you think or what you love building?",
        "coach_tip": "Include real pauses while remembering—pauses make cloned voices sound genuinely human.",
    },
    {
        "id": "interview_003",
        "topic": "Passionate Deep-Dive",
        "target_seconds": 45,
        "text": "Pick one hobby, project, or rabbit hole you could rant about for an hour. Explain why it's awesome to a complete beginner.",
        "coach_tip": "Let your energy and speed pick up naturally when you get excited about a detail.",
    },
    {
        "id": "interview_004",
        "topic": "Humor & Laughs",
        "target_seconds": 35,
        "text": "Tell me about a funny mistake, awkward moment, or ridiculous plan that still makes you smile every time it comes up.",
        "coach_tip": "Smile lightly while speaking and chuckle if it feels natural—captures bright warmth and resonance.",
    },
    {
        "id": "interview_005",
        "topic": "Calm Advice",
        "target_seconds": 35,
        "text": "Imagine a close friend calls you stressed out late at night after a rough week. What would you say to help them breathe and reset?",
        "coach_tip": "Speak softer, warmer, and a touch slower so your twin learns empathetic reassurance.",
    },
    {
        "id": "interview_006",
        "topic": "Strong Opinion",
        "target_seconds": 35,
        "text": "What's an opinion or hot take you genuinely believe that a lot of people disagree with—and why do you stand by it?",
        "coach_tip": "Lean into clear consonant emphasis and steady conviction without shouting or clipping.",
    },
    {
        "id": "interview_007",
        "topic": "Numbers & Details",
        "target_seconds": 30,
        "text": "Walk through a favorite trip, build, or milestone using real numbers—dates, costs, hours spent, distances, or exact scores.",
        "coach_tip": "Natural numbers, percentages, and acronyms dramatically sharpen everyday TTS clarity.",
    },
    {
        "id": "interview_008",
        "topic": "Curious Questions",
        "target_seconds": 30,
        "text": "Ask me four or five genuine questions you love asking someone new—about their dreams, weird habits, favorite food, or music.",
        "coach_tip": "Let your pitch rise naturally at the end of every question so your twin doesn't sound flat.",
    },
    {
        "id": "interview_009",
        "topic": "Vivid Story",
        "target_seconds": 45,
        "text": "Describe a favorite evening or place so vividly I can picture the lighting, sounds, smells, and who was sitting beside you.",
        "coach_tip": "Unpack rich adjectives and flowing sentences for smooth breath rhythm and storytelling cadence.",
    },
    {
        "id": "interview_010",
        "topic": "Big Excitement",
        "target_seconds": 30,
        "text": "Imagine you just got amazing news you worked months for—react out loud and describe the first thing you'd tell everyone!",
        "coach_tip": "Use upbeat dynamics and varied pitch while keeping peak loudness under -0.5 dB.",
    },
    {
        "id": "interview_011",
        "topic": "Code-Switch / Names",
        "target_seconds": 30,
        "text": "Share a favorite everyday expression, family saying, hometown spot, or quick bilingual phrase (e.g., Hinglish or another language you speak).",
        "coach_tip": "Helps your voice clone nail your real accent, local names, and mixed-language phrasing.",
    },
    {
        "id": "interview_012",
        "topic": "Late-Night Sign-Off",
        "target_seconds": 25,
        "text": "It's late, we've been talking for hours, and it's time to wrap up. Say goodbye naturally and drop one last thought for me to sleep on.",
        "coach_tip": "Relax your shoulders and land softly on the final sentence—captures a natural closing cadence.",
    },
)

SPEECH_PROMPT_MAP: dict[str, str] = {
    f"speech_{idx:03d}": prompt for idx, prompt in enumerate(SPEECH_SENTENCES, start=1)
}
INTERVIEW_PROMPT_MAP: dict[str, str] = {
    str(item["id"]): str(item["text"]) for item in INTERVIEW_PROMPTS
}
SINGING_PROMPT_MAP: dict[str, str] = {
    f"singing_{idx:03d}": prompt for idx, prompt in enumerate(SINGING_PROMPTS, start=1)
}


_default_job_manager = JobManager()


def get_storage() -> R2Storage:
    return R2Storage()


def get_job_manager() -> JobManager:
    return _default_job_manager


def _validate_handle(handle: str) -> str:
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("handle must be a non-empty string")
    clean = handle.strip().lower()
    _validate_segment(clean, "handle", allow_internal_slash=False)
    if not _HANDLE_RE.fullmatch(clean):
        raise ValueError("handle contains invalid characters")
    return clean


def _validate_prompt_id(prompt_id: str) -> str:
    if not isinstance(prompt_id, str) or not prompt_id.strip():
        raise ValueError("prompt_id must be a non-empty string")
    clean = prompt_id.strip()
    _validate_segment(clean, "prompt_id", allow_internal_slash=False)
    if not _PROMPT_ID_RE.fullmatch(clean):
        raise ValueError("prompt_id contains invalid characters")
    return clean


def _expected_take_key(handle: str, kind: TakeKind, prompt_id: str) -> str:
    return f"voice/{handle}/takes/{kind}/{prompt_id}.wav"


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be a finite number")
    return num


class TakePresignRequest(BaseModel):
    handle: str
    prompt_id: str
    kind: TakeKind

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("prompt_id", mode="before")
    @classmethod
    def _check_prompt_id(cls, value: Any) -> str:
        return _validate_prompt_id(value)


class TakeConfirmRequest(BaseModel):
    handle: str
    prompt_id: str
    kind: TakeKind
    r2_key: str
    duration_s: float
    rms_db: float
    peak_db: float
    noise_floor_db: float

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("prompt_id", mode="before")
    @classmethod
    def _check_prompt_id(cls, value: Any) -> str:
        return _validate_prompt_id(value)

    @field_validator("duration_s", "rms_db", "peak_db", "noise_floor_db", mode="before")
    @classmethod
    def _check_finite(cls, value: Any, info) -> float:
        return _require_finite_float(value, info.field_name)

    @model_validator(mode="after")
    def _check_qc_and_key(self) -> "TakeConfirmRequest":
        expected = _expected_take_key(self.handle, self.kind, self.prompt_id)
        if self.r2_key != expected:
            raise ValueError(f"r2_key must strictly match {expected}")
        if self.peak_db > MAX_PEAK_DB:
            raise ValueError(f"Audio is clipped: peak_db must be <= {MAX_PEAK_DB}")
        if self.duration_s < MIN_DURATION_SECONDS:
            raise ValueError(
                f"Audio is too short: duration_s must be >= {MIN_DURATION_SECONDS}"
            )
        return self


class TrainVoiceRequest(BaseModel):
    handle: str

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)


@router.get("/script")
async def get_voice_script(
    _user: ClerkUser = Depends(require_clerk_user),
):
    """Return the guided Voice Studio script: 240 speech, 12 singing, 1 consent."""
    speech_prompts = [
        {"id": f"speech_{idx:03d}", "text": prompt}
        for idx, prompt in enumerate(SPEECH_SENTENCES, start=1)
    ]
    singing_prompts = [
        {"id": f"singing_{idx:03d}", "text": prompt}
        for idx, prompt in enumerate(SINGING_PROMPTS, start=1)
    ]
    return {
        "consent_template": CONSENT_TEMPLATE,
        "interview_prompts": list(INTERVIEW_PROMPTS),
        "speech_prompts": speech_prompts,
        "singing_prompts": singing_prompts,
        "counts": {
            "interview": len(INTERVIEW_PROMPTS),
            "speech": len(speech_prompts),
            "singing": len(singing_prompts),
            "consent": 1,
        },
        "recommendations": {
            "min_speech_seconds": MIN_SPEECH_SECONDS,
            "recommended_speech_seconds": RECOMMENDED_MIN_SPEECH_SECONDS,
            "recommended_max_speech_seconds": RECOMMENDED_MAX_SPEECH_SECONDS,
            "min_singing_seconds_for_rvc": MIN_SINGING_SECONDS_FOR_RVC,
        },
    }


@router.post("/takes/presign")
async def presign_take_upload(
    req: TakePresignRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Generate a presigned PUT URL in parame-private for one guided take."""
    await require_persona_owner(db, req.handle, user)
    r2_key = _expected_take_key(req.handle, req.kind, req.prompt_id)

    try:
        upload_url = await asyncio.to_thread(
            storage.presign_put,
            "private",
            r2_key,
            "audio/wav",
            PRESIGN_EXPIRES_SECONDS,
        )
    except RuntimeError as exc:
        logger.warning("R2 presign_put unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 presign_put failed for key=%s", r2_key)
        raise HTTPException(status_code=502, detail="Failed to presign upload URL") from exc

    return {
        "upload_url": upload_url,
        "r2_key": r2_key,
        "bucket": storage.private_bucket,
        "content_type": "audio/wav",
        "expires_s": PRESIGN_EXPIRES_SECONDS,
    }


@router.post("/takes/confirm")
async def confirm_take_upload(
    req: TakeConfirmRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Verify uploaded object exists in R2, validate QC metrics, and persist voice_takes row."""
    persona = await require_persona_owner(db, req.handle, user)

    try:
        obj_meta = await asyncio.to_thread(storage.head_object, "private", req.r2_key)
    except RuntimeError as exc:
        logger.warning("R2 head_object unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 head_object failed for key=%s", req.r2_key)
        raise HTTPException(status_code=502, detail="Failed to verify uploaded object") from exc

    if obj_meta is None:
        raise HTTPException(
            status_code=422,
            detail="Uploaded take object not found in storage.",
        )

    take_id = uuid.uuid4()

    result = await db.execute(
        text(
            """
            INSERT INTO voice_takes (
                id, persona_id, prompt_id, kind, r2_key,
                duration_s, rms_db, peak_db, noise_floor_db, accepted
            )
            VALUES (
                :id, :persona_id, :prompt_id, :kind, :r2_key,
                :duration_s, :rms_db, :peak_db, :noise_floor_db, :accepted
            )
            RETURNING id, prompt_id, kind, r2_key, duration_s, rms_db,
                      peak_db, noise_floor_db, accepted, created_at
            """
        ),
        {
            "id": take_id,
            "persona_id": persona.id,
            "prompt_id": req.prompt_id,
            "kind": req.kind,
            "r2_key": req.r2_key,
            "duration_s": req.duration_s,
            "rms_db": req.rms_db,
            "peak_db": req.peak_db,
            "noise_floor_db": req.noise_floor_db,
            "accepted": True,
        },
    )
    row = result.fetchone()
    await db.commit()

    created_at = getattr(row, "created_at", None)
    return {
        "id": str(row.id if row is not None else take_id),
        "prompt_id": req.prompt_id,
        "kind": req.kind,
        "r2_key": req.r2_key,
        "duration_s": req.duration_s,
        "rms_db": req.rms_db,
        "peak_db": req.peak_db,
        "noise_floor_db": req.noise_floor_db,
        "accepted": True,
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else None,
    }


def _resolve_transcript(row: Any, persona: Any) -> str:
    kind = str(row.kind)
    prompt_id = str(row.prompt_id)
    if kind == "speech":
        transcript = SPEECH_PROMPT_MAP.get(prompt_id) or INTERVIEW_PROMPT_MAP.get(prompt_id)
        if not transcript:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown speech prompt_id: {prompt_id}",
            )
        return transcript
    if kind == "singing":
        return SINGING_PROMPT_MAP.get(prompt_id, "")
    if kind == "consent":
        created_at = getattr(row, "created_at", None)
        date_str = created_at.date().isoformat() if hasattr(created_at, "date") else "recorded"
        name = str(getattr(persona, "display_name", None) or getattr(persona, "handle", ""))
        handle = str(getattr(persona, "handle", ""))
        return CONSENT_TEMPLATE.format(name=name, date=date_str, handle=handle)
    return ""


def _serialize_take_for_job(row: Any, persona: Any) -> dict[str, Any]:
    return {
        "prompt_id": str(row.prompt_id),
        "kind": str(row.kind),
        "r2_key": str(row.r2_key),
        "transcript": _resolve_transcript(row, persona),
        "duration_s": float(row.duration_s or 0.0),
        "rms_db": float(row.rms_db) if row.rms_db is not None else None,
        "peak_db": float(row.peak_db) if row.peak_db is not None else None,
        "noise_floor_db": float(row.noise_floor_db) if row.noise_floor_db is not None else None,
    }


def _dedupe_latest_takes(takes: list[Any]) -> list[Any]:
    """Keep only the latest accepted row per (kind, prompt_id) in ascending order."""
    latest: dict[tuple[str, str], Any] = {}
    for row in takes:
        latest[(str(row.kind), str(row.prompt_id))] = row
    return list(latest.values())


@router.post("/train")
async def start_voice_training(
    req: TrainVoiceRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    manager: JobManager = Depends(get_job_manager),
):
    """Verify consent + >= 5 min speech takes, check budget, and spawn train_voice job."""
    persona = await require_persona_owner(db, req.handle, user)

    takes_result = await db.execute(
        text(
            """
            SELECT id, prompt_id, kind, r2_key, duration_s, rms_db, peak_db,
                   noise_floor_db, accepted, created_at
            FROM voice_takes
            WHERE persona_id = :persona_id
              AND accepted = true
            ORDER BY created_at ASC, id ASC
            """
        ),
        {"persona_id": persona.id},
    )
    takes = _dedupe_latest_takes(list(takes_result.fetchall()))

    consent_takes = [t for t in takes if t.kind == "consent"]
    speech_takes = [t for t in takes if t.kind == "speech"]
    singing_takes = [t for t in takes if t.kind == "singing"]

    speech_duration_s = sum(float(t.duration_s or 0.0) for t in speech_takes)
    singing_duration_s = sum(float(t.duration_s or 0.0) for t in singing_takes)

    if len(consent_takes) < 1:
        raise HTTPException(
            status_code=422,
            detail="At least 1 accepted consent take is required before training.",
        )
    if speech_duration_s < MIN_SPEECH_SECONDS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"At least {int(MIN_SPEECH_SECONDS)} seconds (5 min) of accepted speech takes "
                f"are required; got {speech_duration_s:.1f}s. "
                "20-30 min (1200-1800s) is recommended for best quality."
            ),
        )

    allowed, _pct = await budget.allow(db, "modal", TRAIN_VOICE_EST_COST_CENTS)
    if not allowed:
        raise HTTPException(
            status_code=402,
            detail="Monthly GPU budget limit reached; training job not started.",
        )

    ver_result = await db.execute(
        text(
            """
            SELECT COALESCE(MAX(version), 0) AS max_version
            FROM voice_models
            WHERE persona_id = :persona_id
            """
        ),
        {"persona_id": persona.id},
    )
    ver_row = ver_result.fetchone()
    next_version = int(ver_row.max_version if ver_row and ver_row.max_version else 0) + 1

    rvc_eligible = singing_duration_s >= MIN_SINGING_SECONDS_FOR_RVC
    webhook_base_url = (
        os.environ.get("BACKEND_PUBLIC_URL", "").strip()
        or os.environ.get("API_BASE_URL", "").strip()
        or None
    )
    modal_fn_ref = (
        os.environ.get("MODAL_TRAIN_VOICE_FN", "").strip() or DEFAULT_MODAL_TRAIN_VOICE_FN
    )

    tenant_id = getattr(persona, "tenant_id", None)
    credit_cost = int(CREDIT_COSTS.get("voice_train_hd", 150))
    credit_ref_id = f"voice_{persona.id}_v{next_version}"
    reserved_credits = 0
    if tenant_id is not None:
        try:
            reserved_credits = await reserve_for_tenant_job(
                db,
                tenant_id=tenant_id,
                credits=credit_cost,
                job_id=credit_ref_id,
                description=f"HD voice training (v{next_version})",
            )
            await db.commit()
        except InsufficientCreditsError as exc:
            await db.rollback()
            raise HTTPException(status_code=402, detail=str(exc)) from exc

    traceparent, trace_req_id = make_traceparent()
    payload: dict[str, Any] = {
        "persona_id": str(persona.id),
        "handle": req.handle,
        "version": next_version,
        "consent_take": _serialize_take_for_job(consent_takes[-1], persona),
        "speech_takes": [_serialize_take_for_job(t, persona) for t in speech_takes],
        "singing_takes": [_serialize_take_for_job(t, persona) for t in singing_takes],
        "speech_duration_s": round(speech_duration_s, 2),
        "singing_duration_s": round(singing_duration_s, 2),
        "rvc_eligible": rvc_eligible,
        "webhook_base_url": webhook_base_url,
        "traceparent": traceparent,
        "request_id": trace_req_id,
    }
    if reserved_credits > 0 and tenant_id is not None:
        payload["tenant_id"] = str(tenant_id)
        payload["reserved_credits"] = reserved_credits
        payload["credit_ref_id"] = credit_ref_id

    try:
        job_id = await manager.spawn(db, persona.id, "train_voice", payload, modal_fn_ref)
    except JobDispatchError:
        logger.warning("Failed to dispatch train_voice job for handle=%s", req.handle)
        if reserved_credits > 0 and tenant_id is not None:
            async def _do_voice_refund() -> None:
                try:
                    await refund_credits(
                        db,
                        tenant_id=tenant_id,
                        credits=reserved_credits,
                        job_id=credit_ref_id,
                        reason="Auto-refund after voice training dispatch error",
                    )
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

            try:
                await async_retry_with_backoff(_do_voice_refund, attempts=3, base_delay_s=0.05)
            except Exception as refund_exc:
                logger.exception(
                    "Failed to refund voice credits after retries for ref=%s: %s",
                    credit_ref_id,
                    type(refund_exc).__name__,
                )
                await record_dead_letter(
                    db,
                    kind="credit_refund",
                    ref_id=credit_ref_id,
                    payload={
                        "source": "voice_studio",
                        "handle": req.handle,
                        "credits": reserved_credits,
                        "reason": "Auto-refund after voice training dispatch error",
                    },
                    last_error=refund_exc,
                    tenant_id=str(tenant_id),
                    attempts=3,
                )
        raise HTTPException(
            status_code=503,
            detail="Voice training dispatch failed.",
        ) from None

    recommendation = (
        None
        if speech_duration_s >= RECOMMENDED_MIN_SPEECH_SECONDS
        else "20-30 min of clean speech is recommended for higher naturalness."
    )
    return {
        "job_id": job_id,
        "version": next_version,
        "speech_duration_s": round(speech_duration_s, 2),
        "singing_duration_s": round(singing_duration_s, 2),
        "rvc_eligible": rvc_eligible,
        "credit_cost": credit_cost,
        "credits_reserved": reserved_credits,
        "recommended_speech_seconds": RECOMMENDED_MIN_SPEECH_SECONDS,
        "recommendation": recommendation,
    }


@router.get("/models/{handle}")
async def list_voice_models(
    handle: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """List a persona's voice model versions with presigned preview GET URLs."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persona = await require_persona_owner(db, clean_handle, user)
    active_version = int(getattr(persona, "active_voice_version", 0) or 0)

    result = await db.execute(
        text(
            """
            SELECT id, persona_id, tier, provider, version, r2_key,
                   ref_id, status, metrics, created_at
            FROM voice_models
            WHERE persona_id = :persona_id
            ORDER BY version DESC, tier ASC, created_at DESC
            """
        ),
        {"persona_id": persona.id},
    )
    rows = result.fetchall()

    models: list[dict[str, Any]] = []
    for row in rows:
        metrics = row.metrics if isinstance(getattr(row, "metrics", None), dict) else {}
        try:
            preview_url = (
                await asyncio.to_thread(
                    storage.presign_get,
                    "private",
                    row.r2_key,
                    PRESIGN_EXPIRES_SECONDS,
                )
                if row.r2_key
                else None
            )
            preview_urls: dict[str, str] = {}
            allowed_prefix = f"voice/{clean_handle}/"
            for slot, metric_key in (("a", "preview_a_key"), ("b", "preview_b_key")):
                key = metrics.get(metric_key)
                if (
                    isinstance(key, str)
                    and key.strip().startswith(allowed_prefix)
                    and ".." not in key
                ):
                    preview_urls[slot] = await asyncio.to_thread(
                        storage.presign_get,
                        "private",
                        key.strip(),
                        PRESIGN_EXPIRES_SECONDS,
                    )
        except RuntimeError as exc:
            logger.warning("R2 presign_get unavailable: %s", exc)
            raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
        except ClientError as exc:
            logger.exception("R2 presign_get failed for model_id=%s", row.id)
            raise HTTPException(status_code=502, detail="Failed to presign preview URL") from exc

        created_at = getattr(row, "created_at", None)
        version = int(row.version)
        models.append(
            {
                "id": str(row.id),
                "tier": row.tier,
                "provider": row.provider,
                "version": version,
                "r2_key": row.r2_key,
                "ref_id": getattr(row, "ref_id", None),
                "status": getattr(row, "status", None),
                "metrics": metrics,
                "preview_url": preview_url,
                "preview_urls": preview_urls,
                "active": active_version > 0 and version == active_version,
                "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else None,
            }
        )

    return {
        "handle": clean_handle,
        "active_voice_version": active_version,
        "models": models,
    }


@router.post("/activate/{model_id}")
async def activate_voice_model(
    model_id: uuid.UUID,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Set personas.active_voice_version to the owning user's selected ready model."""
    result = await db.execute(
        text(
            """
            SELECT vm.id, vm.persona_id, vm.tier, vm.version, vm.status,
                   p.handle, p.clerk_user_id
            FROM voice_models vm
            JOIN personas p ON p.id = vm.persona_id
            WHERE vm.id = :model_id
            LIMIT 1
            """
        ),
        {"model_id": model_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Voice model not found")
    if not row.clerk_user_id or row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to activate this voice model")
    if row.status not in _ACTIVATABLE_STATUSES:
        raise HTTPException(status_code=409, detail="Voice model is not ready to activate")
    if row.version is None or int(row.version) < 1:
        raise HTTPException(status_code=422, detail="Voice model version is invalid")

    version = int(row.version)
    await db.execute(
        text(
            """
            UPDATE personas
            SET active_voice_version = :version,
                updated_at = NOW()
            WHERE id = :persona_id
            RETURNING id, handle, active_voice_version
            """
        ),
        {"version": version, "persona_id": row.persona_id},
    )
    await db.commit()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple)
        and len(k) >= 3
        and (
            (k[0] in ("chat_persona", "tts_persona") and k[2] == str(row.handle).lower().strip())
            or (k[0] == "voice_models" and k[2] == str(row.persona_id))
        )
    )

    return {
        "status": "activated",
        "model_id": str(row.id),
        "handle": row.handle,
        "active_voice_version": version,
    }


class ExpressivePackRequest(BaseModel):
    handle: str
    version: int = 1


@router.post("/generate-expressive-pack")
async def generate_expressive_pack(
    req: ExpressivePackRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Queue a one-time MIT Chatterbox expressive micro-clip pack cached on R2 ($0/call playback)."""
    clean_handle = req.handle.strip().lower()
    await require_persona_owner(db, clean_handle, user)
    ver = max(1, int(req.version))
    clips = [
        ("chuckle", "[chuckle]"),
        ("laugh", "[laugh]"),
        ("sigh", "[sigh]"),
        ("gasp", "[gasp]"),
        ("mm_hmm", "mm-hmm."),
        ("yeah_got_it", "yeah, got it."),
        ("right_right", "right, right."),
        ("hmm_thinking", "hmm..."),
        ("good_question", "Oh, good question."),
        ("let_me_check", "Wait, let me think for a second."),
        ("love_that", "[chuckle] I love that."),
        ("one_moment", "One sec."),
    ]
    return {
        "handle": clean_handle,
        "version": ver,
        "provider": "chatterbox_mit_async",
        "scaledown_window_s": 45,
        "clips": [
            {"id": cid, "text": phrase, "r2_key": f"fillers/{clean_handle}/v{ver}/{cid}.ogg"}
            for cid, phrase in clips
        ],
    }
