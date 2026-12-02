// main.js — kirish nuqtasi: Telegram auth, ekranlarni almashtirish
import { initTelegram, tg } from "./config.js";
import { api } from "./api.js";
import { getState, setState } from "./state.js";
import { initLobby, stopLobby } from "./screens/lobby.js?v=17";
import { initRoom, stopRoom } from "./screens/room.js?v=17";
import { initGame, stopGame } from "./screens/game.js?v=17";
import { initRoomChoice, stopRoomChoice } from "./screens/roomChoice.js?v=17";
import { initCreateCode, stopCreateCode } from "./screens/createCode.js?v=17";
import { initTournamentLobby, stopTournamentLobby } from "./screens/tournamentLobby.js?v=17";
import { initTournament, stopTournament } from "./screens/tournament.js?v=17";

const SCREENS = [
  "lobby",
  "room",
  "game",
  "room-choice",
  "create-code",
  "tournament-lobby",
  "tournament",
];

export function showScreen(name) {
  SCREENS.forEach((id) => {
    document.getElementById(id + "-screen").classList.add("hidden");
  });

  document.getElementById(name + "-screen").classList.remove("hidden");

  if (name !== "lobby") stopLobby();
  if (name !== "room") stopRoom();
  if (name !== "game") stopGame();
  if (name !== "room-choice") stopRoomChoice();
  if (name !== "create-code") stopCreateCode();
  if (name !== "tournament-lobby") stopTournamentLobby();
  if (name !== "tournament") stopTournament();

  if (name === "lobby") initLobby();
  else if (name === "room") initRoom(getState().roomId);
  else if (name === "game") initGame();
  else if (name === "room-choice") initRoomChoice();
  else if (name === "create-code") initCreateCode();
  else if (name === "tournament-lobby") initTournamentLobby();
  else if (name === "tournament") initTournament();
}

function _parseStartParam() {
  // Telegram Mini App deep link: t.me/<bot>?startapp=trny_<id>_<token>
  // yoki oddiy start param. Bot/config aniqlangach bu qism to'liqlanadi.
  try {
    const startParam = tg?.initDataUnsafe?.start_param;
    if (!startParam || !startParam.startsWith("trny_")) return null;
    const remainder = startParam.slice("trny_".length);
    const separator = remainder.indexOf("_");
    if (separator <= 0) return null;
    const tournamentId = remainder.slice(0, separator);
    const inviteToken = remainder.slice(separator + 1);
    if (!tournamentId || !inviteToken) return null;
    return { tournamentId: Number(tournamentId), inviteToken };
  } catch (_) {
    return null;
  }
}

async function bootstrap() {
  initTelegram();
  const initData = tg?.initData || "";
  if (!initData) {
    document.body.innerHTML = `<p style="color:#f55;padding:20px">DIAGNOSTIKA: tg.initData bo'sh keldi.</p>`;
    return;
  }
  try {
    const authResult = await api.auth(initData);
    const { token, user } = authResult;
    setState({ token, playerId: user.id });

    const deepLink = _parseStartParam();
    if (deepLink) {
      setState({ tournamentId: deepLink.tournamentId, inviteToken: deepLink.inviteToken });
      showScreen("tournament-lobby");
      return;
    }

    showScreen("lobby");
  } catch (err) {
    document.body.innerHTML = `<p style="color:#f55;padding:20px">Xatolik: ${err.message}</p>`;
  }
}

bootstrap().catch((err) => {
  document.body.innerHTML = `<p style="color:#f55;padding:20px">Xatolik: ${err.message}</p>`;
});