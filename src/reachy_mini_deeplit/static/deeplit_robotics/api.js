/** Deeplit Robotics' JSON-RPC methods, over Pollen's /rpc socket (one socket: same module URL as main.js). */

import { rpcCall } from "../js/api.js";

export const getMemoryOverview = () => rpcCall("memory.overview");
export const listMemoryFacts = (scope) => rpcCall("memory.list", { scope });
export const forgetMemoryFact = (id, scope) => rpcCall("memory.forget", { id, scope });
export const moveMemoryFact = (id, from, to) => rpcCall("memory.move", { id, from, to });
export const clearMemoryFacts = (scope) => rpcCall("memory.clear", { scope });
// Without a scope: the active personality's conversation.
export const forgetConversation = (scope) => rpcCall("memory.forget_conversation", scope ? { scope } : {});

// Deeplit's own cloud services: one address and one key for all of them (Settings).
export const getServicesConfig = () => rpcCall("services.config");
export const setServicesConfig = (changes) => rpcCall("services.set_config", changes);
export const checkServices = () => rpcCall("services.check", {}, { timeoutMs: 20000 });

// Telling the voices in the room apart, with the voice-print service.
export const getSpeakersConfig = () => rpcCall("speakers.config");
export const setSpeakersEnabled = (enabled) => rpcCall("speakers.set_config", { enabled });
export const resetSpeakers = () => rpcCall("speakers.reset");
export const getRecentSpeakers = () => rpcCall("speakers.recent");

// Start with the robot: this app as the daemon's startup app (wake-up, antenna touch).
export const getStartupConfig = () => rpcCall("startup.config");
export const setStartupEnabled = (enabled) => rpcCall("startup.set_enabled", { enabled });

// Live vision on the robot's board (Vision page).
export const getLiveVision = () => rpcCall("live_vision.config");
export const setLiveVisionEnabled = (enabled) => rpcCall("live_vision.set_config", { enabled }, { timeoutMs: 20000 });
export const setLiveVisionGlances = (glances) => rpcCall("live_vision.set_config", { glances });
export const getLiveVisionLog = () => rpcCall("live_vision.log", {}, { timeoutMs: 20000 });
// The same log as a plain download, for windows that ignore downloads made in the page (live_vision_routes.py).
export const LIVE_VISION_LOG_URL = "/deeplit_robotics/live_vision.jsonl";
