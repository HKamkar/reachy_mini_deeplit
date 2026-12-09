/** Display helpers shared by every page. */

/** "user_personalities/noir_detective" -> "Noir Detective"; a hyphen stays: "mini-max" -> "Mini-Max". */
export function personalityName(name) {
  if (!name) return "";
  const capital = (part) => part.charAt(0).toUpperCase() + part.slice(1);
  return name
    .replace(/^user_personalities\//, "")
    .split("_")
    .filter(Boolean)
    .map((word) => word.split("-").map(capital).join("-"))
    .join(" ");
}

/** "space__get_weather" -> "Get Weather". */
export function toolName(id) {
  return personalityName(id.includes("__") ? id.split("__").at(-1) : id);
}

export function plural(count, noun, many = `${noun}s`) {
  return `${count} ${count === 1 ? noun : many}`;
}

/** 12.3 -> "12 ms"; null -> "n/a". */
export function ms(value) {
  return typeof value === "number" ? `${Math.round(value)} ms` : "n/a";
}

/** Seconds ago, in words: "now", "40 s ago", "3 min ago". */
export function ago(seconds) {
  if (seconds == null) return "";
  if (seconds < 5) return "now";
  if (seconds < 90) return `${Math.round(seconds)} s ago`;
  return `${Math.round(seconds / 60)} min ago`;
}

const AVATARS = Object.freeze({
  bored_teenager: "bored-teenager.svg",
  captain_circuit: "captain-circuit.svg",
  chef_bot_appetit: "chef-bot-appetit.svg",
  chess_coach: "chess-coach.svg",
  cosmic_kitchen: "cosmic-kitchen.svg",
  default: "default.svg",
  hype_bot: "hype-bot.svg",
  mad_scientist_assistant: "mad-scientist.svg",
  mars_rover: "mars-rover.svg",
  nature_documentarian: "nature-doc.svg",
  noir_detective: "noir-detective.svg",
  queen_antennette: "queen-antennette.svg",
  sorry_bro: "sorry-bro.svg",
  time_traveler: "time-traveler.svg",
  victorian_butler: "victorian-butler.svg",
});

/**
 * A built-in personality's drawing (Pollen's art, 128 px WebP: 4-6 kB each instead of 100-240 kB SVGs). A
 * personality made on the robot (user_personalities/<name>) shows its own avatar.webp, or the default drawing
 * (deeplit_robotics/app_routes.py).
 */
export function avatarFor(name) {
  const own = String(name || "").match(/^user_personalities\/([a-z0-9_-]+)$/);
  if (own) return `/deeplit_robotics/avatar/${own[1]}`;
  return `/static/deeplit_robotics/av/${(AVATARS[name] || AVATARS.default).replace(".svg", ".webp")}`;
}
