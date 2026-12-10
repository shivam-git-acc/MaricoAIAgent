/**
 * Which installed voice reads the agent's line.
 *
 * Left to the browser, this goes wrong in a way that is embarrassing on a sales call.
 * `SpeechSynthesisUtterance.lang = 'hi-IN'` is a request, not an instruction: if no
 * voice is attached the browser falls back to its own default, which is whatever sits
 * first in the platform's list. On the machine this was found on, that default read
 * Devanagari in a Chinese voice. The retailer hears a Marico telecaller who is not
 * from anywhere near India.
 *
 * So the voice is chosen rather than hoped for, in a stated order of preference:
 *
 * 1. The exact tag — a real `hi-IN` voice is what we want.
 * 2. The same language in any region — espeak publishes Hindi as plain `hi`, with no
 *    region at all, and it is a far better reader of Hindi than anything else here.
 * 3. **Any Indian voice.** An `en-IN` voice reading Devanagari is wrong, and it is
 *    still the best wrong answer available: the accent is right, the numbers and the
 *    English brand names in "Parachute 500 ml" come out correctly, and a retailer
 *    hears somebody local. This is the rung that stops the Chinese default.
 *
 * Nothing below that is accepted. A German voice reading Hindi is not a near miss, and
 * leaving the choice unset at least lets the platform pick with its own knowledge.
 *
 * Within a rung the preference is male, because the brief's own illustrative script is
 * a male telecaller and a single consistent voice across a demo is worth more than a
 * marginally clearer one. It is a preference and not a filter: a female Hindi voice
 * beats a male German one every time, which is why gender is scored inside the
 * language rung rather than ahead of it.
 */

/** The parts of `SpeechSynthesisVoice` this needs, so it can be tested without a DOM. */
export interface VoiceLike {
  name: string
  lang: string
}

// Checked before the male patterns, deliberately: "female1" contains "male".
const FEMALE = new RegExp(
  [
    'female',
    'woman',
    // Named Indian female voices across platforms: Windows/Edge, macOS, Google.
    '\\b(heera|kalpana|neerja|swara|veena|aditi|priya|lekha|sangeeta|shruti)\\b',
    // espeak's own variants, which are published as "Hindi+Annie" and the like.
    '\\b(andrea|annie|auntie|belinda|steph\\d?|shelby|anika\\w*|grandma)\\b',
  ].join('|'),
  'i',
)

const MALE = new RegExp(
  [
    'male',
    // Named Indian male voices: Ravi and Hemant on Windows, Madhur on Edge, Rishi on
    // macOS, Prabhat on Google's Hindi set.
    '\\b(ravi|rishi|hemant|madhur|prabhat|kumar|arjun|anand|vikram)\\b',
    '\\b(boris|denis|diogo|hugo|iven\\d?|john|mario|michael|paul|robert|victor|zac)\\b',
  ].join('|'),
  'i',
)

// A real platform voice over one of espeak's generic variants. "Microsoft Ravi" is a
// recorded Indian male; "Hindi+male3" is a formant shift applied to a robot. Both are
// male and only one of them sounds like a person.
const NAMED_INDIAN_MALE = /\b(ravi|rishi|hemant|madhur|prabhat)\b/i

function isIndian(lang: string): boolean {
  return /-in$/i.test(lang.replace('_', '-'))
}

function baseLanguage(tag: string): string {
  return tag.replace('_', '-').split('-')[0]!.toLowerCase()
}

/** How well this voice fits the wanted tag, or null if it does not fit at all. */
function score(voice: VoiceLike, tag: string): number | null {
  const want = tag.replace('_', '-').toLowerCase()
  const have = voice.lang.replace('_', '-').toLowerCase()

  let language: number
  if (have === want) language = 300
  else if (baseLanguage(have) === baseLanguage(want)) language = 200
  else if (isIndian(have)) language = 100
  else return null

  let gender = 0
  if (FEMALE.test(voice.name)) gender = -40
  else if (MALE.test(voice.name)) gender = 40

  return language + gender + (NAMED_INDIAN_MALE.test(voice.name) ? 15 : 0)
}

/**
 * The best installed voice for this language tag, or null to let the browser decide.
 *
 * Null is returned only when nothing Indian and nothing in the right language is
 * installed. That is a real state -- a fresh Linux Chrome with no speech-dispatcher
 * running publishes no voices at all -- and in it the honest move is to set the tag
 * and leave the choice alone rather than to pick a voice from the wrong continent.
 */
export function pickVoice(voices: readonly VoiceLike[], tag: string | null): VoiceLike | null {
  if (!tag || voices.length === 0) return null

  let best: VoiceLike | null = null
  let bestScore = -Infinity
  for (const voice of voices) {
    const fit = score(voice, tag)
    // Strictly greater, so the earliest voice wins a tie. Platforms list their better
    // voices first, and a stable choice matters: the same agent should not change
    // voice between one sentence and the next.
    if (fit !== null && fit > bestScore) {
      best = voice
      bestScore = fit
    }
  }
  return best
}
