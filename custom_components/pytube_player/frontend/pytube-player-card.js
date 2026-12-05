// Pytube Player card: one card for every pytube_player speaker, drawn after the R1 Control app
// (Material 3 shapes, the dashboard theme's colours). Served by the integration, loaded as a
// Lovelace resource. Config:
//
//   type: custom:pytube-player-card
//   speakers:
//     - { entity: media_player.pytube_r1, name: R1 }
//     - { entity: media_player.pytube_luom, name: Lượm }
//
// The playlists are the integration's (pytube_player/playlists/subscribe): each speaker's shelf shows
// those meant for it, and an admin edits, adds, removes and reorders them here.

const TRACK_URI = "pytube_player://track/";
const PLAYLIST_URI = "pytube_player://playlist/";
const PAGE = 60;
const STORE_KEY = "pytube-player-card.speaker";
const RECENT_KEY = "pytube-player-card.recent";
const RECENT_MAX = 8;
const IDLE = { phase: "idle", query: "", tracks: [], failed: [] };

const T = {
  nothing: "Chưa phát gì",
  pickPlaylist: "Chọn một playlist bên dưới",
  resume: "Bấm phát để nghe tiếp",
  playlists: "Playlists",
  queue: (n) => (n ? `Danh sách phát · ${n} bài` : "Danh sách phát"),
  queueEmpty: "Danh sách trống cho tới khi một playlist được phát",
  search: "Tìm bài hát, ca sĩ, hoặc dán link playlist",
  find: "Tìm",
  searching: "Đang tìm…",
  found: (q, n) => `“${q}” · ${n} bài`,
  noneFound: (q) => `Không tìm thấy bài nào cho “${q}”`,
  failed: (ks) => `Không tìm được: ${ks.join(", ")}`,
  backToQueue: "Đóng",
  loading: "Đang tải danh sách…",
  unavailable: "Loa không phản hồi",
  play: "Phát",
  pause: "Tạm dừng",
  stop: "Dừng",
  next: "Bài tiếp",
  prev: "Bài trước",
  shuffle: "Xáo trộn",
  repeat: { off: "Không lặp", all: "Lặp cả danh sách", one: "Lặp một bài" },
  volume: "Âm lượng",
  clear: "Xoá",
  edit: "Sửa playlist",
  done: "Xong",
  add: "Thêm playlist",
  noPlaylists: "Chưa có playlist nào",
  name: "Tên",
  icon: "Icon (vd mdi:guitar-acoustic)",
  links: "Link playlist YouTube",
  addLink: "Thêm link",
  mixHint: "Nhiều link: mỗi lần phát chọn ngẫu nhiên một playlist",
  speakers: "Hiện trên loa",
  everySpeaker: "Không chọn loa nào thì hiện trên mọi loa",
  allSpeakers: "Mọi loa",
  save: "Lưu",
  cancel: "Huỷ",
  remove: "Xoá playlist",
  confirmRemove: (n) => `Xoá playlist “${n}”?`,
  drag: "Kéo để đổi thứ tự",
  links_n: (n) => (n > 1 ? `Mix ${n} playlist` : "1 playlist"),
  saveFailed: (m) => `Không lưu được: ${m}`,
};

const recents = () => {
  try {
    const r = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    return Array.isArray(r) ? r.filter((q) => typeof q === "string") : [];
  } catch (e) {
    return [];
  }
};

const clock = (s) => {
  if (!Number.isFinite(s) || s < 0) return "0:00";
  s = Math.floor(s);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

const icon = (name) => {
  const i = document.createElement("ha-icon");
  i.setAttribute("icon", name);
  return i;
};

const iconButton = (name, label, cls) => {
  const b = el("button", "icon-btn " + (cls || ""));
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.append(icon(name));
  return b;
};

class PytubePlayerCard extends HTMLElement {
  setConfig(config) {
    if (!Array.isArray(config.speakers) || !config.speakers.length) {
      throw new Error("pytube-player-card: speakers is required");
    }
    this._config = config;
    this._search = IDLE;
    this._shown = PAGE;
    this._queue = { key: null, current: null, tracks: [] };
    this._built = false;
  }

  set hass(hass) {
    this._hass = hass;
    this._subscribe();
    if (!this._built) this._build();
    if (!this._selected) this._selected = this._initialSpeaker();
    this._render();
  }

  getCardSize() {
    return 12;
  }

  static getStubConfig() {
    return { speakers: [{ entity: "media_player.pytube_r1", name: "R1" }] };
  }

  connectedCallback() {
    this._tick = setInterval(() => this._renderPosition(), 1000);
    if (this._hass) this._subscribe();
  }

  disconnectedCallback() {
    clearInterval(this._tick);
    this._unsubscribe?.then((unsub) => unsub()).catch(() => {});
    this._unsubscribe = null;
  }

  // The integration's playlists, now and after every edit from any screen.
  _subscribe() {
    if (this._unsubscribe || !this._hass.connection || !this.isConnected) return;
    this._unsubscribe = this._hass.connection.subscribeMessage(
      (m) => {
        this._all = m.playlists;
        this._shelfSig = undefined;
        if (this._built) {
          this._renderShelf(this._speaker());
          this._renderEditor();
        }
      },
      { type: "pytube_player/playlists/subscribe" },
    );
    this._unsubscribe.catch(() => (this._unsubscribe = null));
  }

  // ---- state ---------------------------------------------------------------------------------

  _initialSpeaker() {
    const ids = this._config.speakers.map((s) => s.entity);
    const saved = localStorage.getItem(STORE_KEY);
    const playing = ids.find((id) => this._hass.states[id]?.state === "playing");
    return playing || (ids.includes(saved) ? saved : ids[0]);
  }

  _speaker() {
    return this._hass.states[this._selected];
  }

  _target() {
    const t = this._speaker()?.attributes.target;
    return t ? this._hass.states[t] : undefined;
  }

  _call(service, data = {}, domain = "media_player") {
    return this._hass.callService(domain, service, { entity_id: this._selected, ...data });
  }

  _position(st) {
    const a = st.attributes;
    let p = a.media_position || 0;
    if (st.state === "playing" && a.media_position_updated_at) {
      p += (Date.now() - new Date(a.media_position_updated_at).getTime()) / 1000;
    }
    return Math.min(p, a.media_duration || p);
  }

  // ---- building ------------------------------------------------------------------------------

  _build() {
    this._built = true;
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `<style>${STYLE}</style>`;
    const card = el("ha-card");
    root.append(card);

    this.$chips = el("div", "chips");

    this.$now = el("div", "now");
    this.$art = el("div", "art");
    const scrim = el("div", "scrim");
    this.$noteIcon = icon("mdi:music-note");
    this.$noteIcon.classList.add("note");
    this.$stop = iconButton("mdi:stop", T.stop, "round tonal stop");
    this.$stop.onclick = () => this._call("media_stop");
    this.$title = el("div", "title");
    this.$artist = el("div", "artist");
    this.$play = iconButton("mdi:play", T.play, "round big");
    this.$play.onclick = () => this._togglePlay();
    this.$seek = el("input", "seek");
    this.$seek.type = "range";
    this.$seek.min = 0;
    this.$seek.step = 1;
    this.$seek.setAttribute("aria-label", "Tua");
    this.$seek.oninput = () => {
      this._seeking = true;
      this.$elapsed.textContent = clock(+this.$seek.value);
      this._paintSeek();
    };
    this.$seek.onchange = () => {
      this._seeking = false;
      this._call("media_seek", { seek_position: +this.$seek.value });
    };
    this.$elapsed = el("span", "time");
    this.$total = el("span", "time");
    this.$shuffle = iconButton("mdi:shuffle-variant", T.shuffle, "small");
    this.$shuffle.onclick = () => this._call("shuffle_set", { shuffle: !this._speaker().attributes.shuffle });
    this.$prev = iconButton("mdi:skip-previous", T.prev, "small");
    this.$prev.onclick = () => this._call("media_previous_track");
    this.$next = iconButton("mdi:skip-next", T.next, "small");
    this.$next.onclick = () => this._call("media_next_track");
    this.$repeat = iconButton("mdi:repeat", T.repeat.all, "small");
    this.$repeat.onclick = () => {
      const order = ["off", "all", "one"];
      const now = this._speaker().attributes.repeat || "all";
      this._call("repeat_set", { repeat: order[(order.indexOf(now) + 1) % 3] });
    };
    this.$error = el("div", "error");

    const head = el("div", "head");
    const words = el("div", "words");
    words.append(this.$title, this.$artist);
    const side = el("div", "side");
    side.append(this.$stop, this.$play);
    head.append(words, side);
    const seekRow = el("div", "seek-row");
    seekRow.append(this.$seek);
    const times = el("div", "times");
    times.append(this.$elapsed, this.$total);
    const transport = el("div", "transport");
    transport.append(this.$shuffle, this.$prev, this.$next, this.$repeat);
    const body = el("div", "body");
    body.append(this.$noteIcon, head, seekRow, times, transport, this.$error);
    this.$now.append(this.$art, scrim, body);

    this.$volume = el("label", "volume");
    this.$volumeFill = el("div", "fill");
    this.$volumeIcon = icon("mdi:volume-high");
    this.$volumeText = el("span", "pct");
    this.$volumeInput = el("input");
    this.$volumeInput.type = "range";
    this.$volumeInput.min = 0;
    this.$volumeInput.max = 100;
    this.$volumeInput.setAttribute("aria-label", T.volume);
    this.$volumeInput.oninput = () => {
      this._dragVolume = +this.$volumeInput.value;
      this._paintVolume(this._dragVolume);
    };
    this.$volumeInput.onchange = () => {
      this._call("volume_set", { volume_level: +this.$volumeInput.value / 100 });
      setTimeout(() => (this._dragVolume = null), 1500);
    };
    const volumeFace = el("div", "face");
    volumeFace.append(this.$volumeIcon, this.$volumeText);
    this.$volume.append(this.$volumeFill, volumeFace, this.$volumeInput);

    this.$shelfTitle = el("div", "section shelf-head");
    this.$editToggle = iconButton("mdi:pencil", T.edit, "edit-toggle");
    this.$editToggle.onclick = () => this._toggleEditing();
    this.$shelfTitle.append(el("span", null, T.playlists), this.$editToggle);
    this.$shelf = el("div", "shelf");
    this.$editor = el("div", "editor");
    this.$editor.hidden = true;

    const searchRow = el("div", "search-row");
    const searchBox = el("label", "search");
    this.$search = el("input");
    this.$search.type = "search";
    this.$search.enterKeyHint = "search";
    this.$search.placeholder = T.search;
    this.$search.oninput = () => this._renderSearchControls();
    this.$search.onkeydown = (e) => {
      if (e.key === "Enter") this._find(this.$search.value);
    };
    this.$clear = iconButton("mdi:close", T.clear, "small clear");
    this.$clear.onclick = () => {
      this.$search.value = "";
      this._showQueue();
      this.$search.focus();
    };
    searchBox.append(icon("mdi:magnify"), this.$search, this.$clear);
    this.$find = iconButton("mdi:magnify", T.find, "find");
    this.$find.onclick = () => this._find(this.$search.value);
    searchRow.append(searchBox, this.$find);
    this.$recents = el("div", "recents");
    this.$listTitle = el("div", "section list-title");
    this.$listTitleText = el("span");
    this.$back = el("button", "back", T.backToQueue);
    this.$back.type = "button";
    this.$back.onclick = () => {
      this.$search.value = "";
      this._showQueue();
    };
    this.$listTitle.append(this.$listTitleText, this.$back);
    this.$list = el("div", "list");
    this.$more = el("div", "more");
    this._observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && this._rows().length > this._shown) {
          this._shown += PAGE;
          this._renderList();
        }
      },
      { root: this.$list },
    );
    this._observer.observe(this.$more);

    card.append(
      this.$chips,
      this.$now,
      this.$volume,
      this.$shelfTitle,
      this.$shelf,
      this.$editor,
      searchRow,
      this.$recents,
      this.$listTitle,
      this.$list,
    );
    this._renderSearchControls();
  }

  // ---- rendering -----------------------------------------------------------------------------

  _render() {
    this._renderChips();
    const st = this._speaker();
    if (st !== this._lastState || this._target() !== this._lastTarget) {
      this._lastState = st;
      this._lastTarget = this._target();
      this._renderNow(st);
      this._renderVolume();
      this._renderShelf(st);
      this._fetchQueue(st);
    }
  }

  _renderChips() {
    const states = this._config.speakers.map((s) => this._hass.states[s.entity]);
    const sig = states.map((s) => s?.state).join() + this._selected;
    if (sig === this._chipSig) return;
    this._chipSig = sig;
    this.$chips.replaceChildren(
      ...this._config.speakers.map((s, i) => {
        const st = states[i];
        const name = s.name || (st?.attributes.friendly_name || s.entity).replace(/^Pytube /, "");
        const chip = el("button", "chip");
        chip.type = "button";
        chip.classList.toggle("selected", s.entity === this._selected);
        if (st?.state === "playing") chip.append(icon("mdi:music-note"));
        else if (s.entity === this._selected) chip.append(icon("mdi:check"));
        chip.append(el("span", null, name));
        chip.onclick = () => this._select(s.entity);
        return chip;
      }),
    );
  }

  _select(entity) {
    if (entity === this._selected) return;
    this._selected = entity;
    localStorage.setItem(STORE_KEY, entity);
    this._lastState = undefined;
    this._render();
  }

  _renderNow(st) {
    const a = st?.attributes || {};
    const state = st?.state || "unavailable";
    const has = !!a.media_title && ["playing", "paused", "buffering"].includes(state);
    this.$now.classList.toggle("empty", !has);
    this.$art.style.backgroundImage = has && a.entity_picture ? `url("${a.entity_picture}")` : "";
    if (has) {
      this.$title.textContent = a.media_title;
      this.$artist.textContent = a.media_artist || "";
    } else if (state === "unavailable") {
      this.$title.textContent = T.unavailable;
      this.$artist.textContent = "";
    } else {
      this.$title.textContent = T.nothing;
      this.$artist.textContent = a.playlist_url ? T.resume : T.pickPlaylist;
    }
    const busy = state === "buffering";
    const playing = state === "playing";
    this.$play.classList.toggle("busy", busy);
    this.$play.querySelector("ha-icon").setAttribute("icon", playing ? "mdi:pause" : "mdi:play");
    this.$play.title = playing ? T.pause : T.play;
    this.$play.disabled = state === "unavailable" || (!has && !a.playlist_url);
    this.$stop.hidden = !has;
    for (const b of [this.$prev, this.$next]) b.disabled = !a.queue_length;
    this.$shuffle.classList.toggle("on", !!a.shuffle);
    const repeat = a.repeat || "all";
    this.$repeat.classList.toggle("on", repeat !== "off");
    this.$repeat.querySelector("ha-icon").setAttribute("icon", repeat === "one" ? "mdi:repeat-once" : repeat === "off" ? "mdi:repeat-off" : "mdi:repeat");
    this.$repeat.title = T.repeat[repeat];
    this.$error.textContent = a.error || "";
    this.$error.hidden = !a.error;
    this.$seek.disabled = !has || !a.media_duration;
    this.$seek.max = a.media_duration || 0;
    this.$total.textContent = clock(a.media_duration || 0);
    this._renderPosition();
  }

  _renderPosition() {
    const st = this._speaker();
    if (!st || this._seeking || !st.attributes.media_title) return;
    const p = this._position(st);
    this.$seek.value = p;
    this.$elapsed.textContent = clock(p);
    this._paintSeek();
  }

  _paintSeek() {
    const max = +this.$seek.max || 1;
    this.$seek.style.setProperty("--fill", `${(100 * +this.$seek.value) / max}%`);
  }

  _renderVolume() {
    if (this._dragVolume != null) return;
    const t = this._target();
    const v = t?.attributes.volume_level;
    this.$volume.classList.toggle("disabled", v == null);
    const pct = v == null ? 0 : Math.round(v * 100);
    this.$volumeInput.value = pct;
    this.$volumeInput.disabled = v == null;
    this._paintVolume(pct);
  }

  _paintVolume(pct) {
    this.$volumeFill.style.width = `${pct}%`;
    this.$volumeText.textContent = `${pct}%`;
    const name = pct === 0 ? "mdi:volume-off" : pct < 34 ? "mdi:volume-low" : pct < 67 ? "mdi:volume-medium" : "mdi:volume-high";
    this.$volumeIcon.setAttribute("icon", name);
  }

  _playlists() {
    return (this._all || []).filter((p) => !p.speakers.length || p.speakers.includes(this._selected));
  }

  _isAdmin() {
    return !!this._hass.user?.is_admin;
  }

  _renderShelf(st) {
    const playlists = this._playlists();
    const sig = this._selected + JSON.stringify(playlists);
    if (sig !== this._shelfSig) {
      this._shelfSig = sig;
      this.$shelf.replaceChildren(
        ...playlists.map((p) => {
          const tile = el("button", "tile");
          tile.type = "button";
          const face = el("div", "tile-face");
          face.append(icon(p.icon));
          tile.append(face, el("div", "tile-name", p.name));
          tile.onclick = () => this._playPlaylist(p);
          tile._playlist = p;
          return tile;
        }),
      );
    }
    this.$editToggle.hidden = !this._isAdmin();
    this.$shelfTitle.hidden = !playlists.length && !this._isAdmin();
    this.$shelf.hidden = !playlists.length || this._editing;
    const playing = st?.attributes.playlist_id || "";
    for (const tile of this.$shelf.children) tile.classList.toggle("active", tile._playlist.id === playing);
  }

  // ---- editing the playlists (admins) ----------------------------------------------------------

  _toggleEditing() {
    this._editing = !this._editing;
    this._form = null;
    this._editError = "";
    this.$editToggle.querySelector("ha-icon").setAttribute("icon", this._editing ? "mdi:check" : "mdi:pencil");
    this.$editToggle.title = this._editing ? T.done : T.edit;
    this._renderShelf(this._speaker());
    this._renderEditor();
  }

  _speakerName(entity) {
    const s = this._config.speakers.find((x) => x.entity === entity);
    return s?.name || (this._hass.states[entity]?.attributes.friendly_name || entity).replace(/^Pytube /, "");
  }

  _renderEditor() {
    this.$editor.hidden = !this._editing;
    if (!this._editing || this._form) return;
    const all = this._all || [];
    const rows = all.map((p, i) => {
      const row = el("div", "edit-row");
      const handle = iconButton("mdi:drag", T.drag, "handle");
      this._dragWith(handle, row, i);
      const face = el("div", "edit-face");
      face.append(icon(p.icon));
      const words = el("div", "row-words");
      words.append(el("div", "row-title", p.name));
      const where = p.speakers.length ? p.speakers.map((e) => this._speakerName(e)).join(", ") : T.allSpeakers;
      words.append(el("div", "row-sub", `${T.links_n(p.sources.length)} · ${where}`));
      const edit = iconButton("mdi:pencil", T.edit, "small");
      edit.onclick = () => this._openForm(p);
      row.append(handle, face, words, edit);
      return row;
    });
    const add = el("button", "add-row");
    add.type = "button";
    add.append(icon("mdi:plus"), el("span", null, T.add));
    add.onclick = () => this._openForm(null);
    const error = el("div", "hint error-hint", this._editError);
    error.hidden = !this._editError;
    this.$editor.replaceChildren(...(rows.length ? rows : [el("div", "hint", T.noPlaylists)]), add, error);
  }

  // A row is dragged by its handle; where it is let go decides its new place.
  _dragWith(handle, row, from) {
    handle.style.touchAction = "none";
    handle.onpointerdown = (e) => {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      const startY = e.clientY;
      row.classList.add("dragging");
      handle.onpointermove = (m) => (row.style.transform = `translateY(${m.clientY - startY}px)`);
      handle.onpointerup = handle.onpointercancel = (u) => {
        handle.onpointermove = handle.onpointerup = handle.onpointercancel = null;
        row.classList.remove("dragging");
        row.style.transform = "";
        const rows = [...this.$editor.querySelectorAll(".edit-row")];
        const to = rows.filter((r) => r !== row && r.getBoundingClientRect().top + r.offsetHeight / 2 < u.clientY).length;
        if (u.type === "pointerup" && to !== from) {
          const list = [...this._all];
          list.splice(to, 0, list.splice(from, 1)[0]);
          this._saveAll(list);
        }
      };
    };
  }

  _openForm(p) {
    this._form = p
      ? { id: p.id, name: p.name, icon: p.icon, sources: [...p.sources], speakers: [...p.speakers] }
      : { id: null, name: "", icon: "mdi:playlist-music", sources: [""], speakers: [] };
    this._editError = "";
    this._renderForm();
  }

  _renderForm() {
    const f = this._form;
    const field = (label, input) => {
      const box = el("label", "field");
      box.append(el("span", "field-label", label), input);
      return box;
    };
    const name = el("input", "text");
    name.value = f.name;
    name.oninput = () => (f.name = name.value);

    const iconPreview = icon(f.icon || "mdi:playlist-music");
    const iconInput = el("input", "text");
    iconInput.value = f.icon;
    iconInput.placeholder = "mdi:playlist-music";
    iconInput.oninput = () => {
      f.icon = iconInput.value.trim();
      iconPreview.setAttribute("icon", f.icon || "mdi:playlist-music");
    };
    const iconRow = el("div", "icon-row");
    iconRow.append(iconPreview, iconInput);

    const links = el("div", "links");
    const drawLinks = () => {
      links.replaceChildren(
        ...f.sources.map((src, i) => {
          const line = el("div", "link-line");
          const input = el("input", "text");
          input.value = src;
          input.placeholder = "https://www.youtube.com/playlist?list=…";
          input.oninput = () => (f.sources[i] = input.value);
          const drop = iconButton("mdi:close", T.clear, "small");
          drop.disabled = f.sources.length === 1;
          drop.onclick = () => {
            f.sources.splice(i, 1);
            drawLinks();
          };
          line.append(input, drop);
          return line;
        }),
      );
      mix.hidden = f.sources.length < 2;
    };
    const mix = el("div", "hint small-hint", T.mixHint);
    const addLink = el("button", "text-btn", T.addLink);
    addLink.type = "button";
    addLink.onclick = () => {
      f.sources.push("");
      drawLinks();
      links.lastChild.querySelector("input").focus();
    };
    drawLinks();

    // Speakers this card does not list are kept as they were.
    const here = this._config.speakers.map((s) => s.entity);
    const chips = el("div", "chips wrap");
    const drawChips = () =>
      chips.replaceChildren(
        ...here.map((entity) => {
          const chip = el("button", "chip");
          chip.type = "button";
          const on = f.speakers.includes(entity);
          chip.classList.toggle("selected", on);
          if (on) chip.append(icon("mdi:check"));
          chip.append(el("span", null, this._speakerName(entity)));
          chip.onclick = () => {
            f.speakers = on ? f.speakers.filter((e) => e !== entity) : [...f.speakers, entity];
            drawChips();
          };
          return chip;
        }),
      );
    drawChips();

    const error = el("div", "hint error-hint", this._editError);
    error.hidden = !this._editError;
    const save = el("button", "filled", T.save);
    save.type = "button";
    save.onclick = () => {
      const row = { ...f, sources: f.sources.map((x) => x.trim()).filter(Boolean) };
      if (!row.id) delete row.id;
      const list = [...(this._all || [])];
      const at = list.findIndex((p) => p.id === f.id);
      if (at >= 0) list[at] = row;
      else list.push(row);
      this._saveAll(list, true);
    };
    const cancel = el("button", "text-btn", T.cancel);
    cancel.type = "button";
    cancel.onclick = () => this._closeForm();
    const actions = el("div", "form-actions");
    if (f.id) {
      const remove = el("button", "text-btn danger", T.remove);
      remove.type = "button";
      remove.onclick = () => {
        if (confirm(T.confirmRemove(f.name))) this._saveAll((this._all || []).filter((p) => p.id !== f.id), true);
      };
      actions.append(remove);
    }
    actions.append(el("span", "grow"), cancel, save);

    this.$editor.replaceChildren(
      field(T.name, name),
      field(T.icon, iconRow),
      field(T.links, links),
      addLink,
      mix,
      field(T.speakers, chips),
      el("div", "hint small-hint", T.everySpeaker),
      error,
      actions,
    );
    if (!f.id) name.focus();
  }

  _closeForm() {
    this._form = null;
    this._editError = "";
    this._renderEditor();
  }

  async _saveAll(list, closeForm = false) {
    try {
      const got = await this._hass.callWS({ type: "pytube_player/playlists/save", playlists: list });
      this._all = got.playlists;
      this._shelfSig = undefined;
      this._renderShelf(this._speaker());
      if (closeForm) this._form = null;
      this._editError = "";
    } catch (e) {
      this._editError = T.saveFailed(e.message || e.code || e);
    }
    if (this._form) this._renderForm();
    else this._renderEditor();
  }

  async _fetchQueue(st) {
    const a = st?.attributes || {};
    const key = [this._selected, a.playlist_url, a.shuffle, a.media_content_id, a.queue_length].join("|");
    if (key === this._queue.key) return;
    this._queue.key = key;
    if (!a.queue_length) {
      this._queue = { key, current: null, tracks: [] };
      this._renderList();
      return;
    }
    if (!this._queue.tracks.length) this._renderList(true);
    try {
      const got = await this._hass.callWS({ type: "pytube_player/queue", entity_id: this._selected });
      if (this._queue.key !== key) return;
      this._queue = { key, current: got.current, tracks: got.tracks };
      if (this._search.phase === "idle") {
        this._shown = PAGE;
        this.$list.scrollTop = 0;
      }
    } catch (e) {
      if (this._queue.key !== key) return;
      this._queue = { key, current: null, tracks: [] };
    }
    this._renderList();
  }

  _rows() {
    return this._search.phase === "idle" ? this._queue.tracks : this._search.tracks;
  }

  _renderSearchControls() {
    const text = this.$search.value.trim();
    this.$clear.hidden = !this.$search.value;
    this.$find.disabled = !text || this._search.phase === "searching";
    const list = recents();
    this.$recents.hidden = this._search.phase !== "idle" || !list.length;
    this.$recents.replaceChildren(
      ...list.map((q) => {
        const chip = el("button", "chip recent");
        chip.type = "button";
        chip.append(icon("mdi:history"), el("span", null, q));
        chip.onclick = () => {
          this.$search.value = q;
          this._find(q);
        };
        return chip;
      }),
    );
  }

  _renderList(loading = false) {
    const s = this._search;
    const searching = s.phase !== "idle";
    this.$back.hidden = !searching;
    this.$listTitleText.textContent = searching ? (s.phase === "done" ? T.found(s.query, s.tracks.length) : T.searching) : T.queue(this._queue.tracks.length);
    this._renderSearchControls();
    const hint = (text) => this.$list.replaceChildren(el("div", "hint", text));
    if (s.phase === "searching") return hint(T.searching);
    if (searching) {
      const notes = s.failed.length ? [el("div", "hint error-hint", T.failed(s.failed))] : [];
      if (!s.tracks.length) return this.$list.replaceChildren(...notes, el("div", "hint", T.noneFound(s.query)));
      return this.$list.replaceChildren(...notes, ...s.tracks.slice(0, this._shown).map((t, i) => this._row(t, i)), this.$more);
    }
    if (loading) return hint(T.loading);
    if (!this._queue.tracks.length) return hint(T.queueEmpty);
    this.$list.replaceChildren(...this._queue.tracks.slice(0, this._shown).map((t) => this._row(t)), this.$more);
  }

  // A queue row has the song's place in the queue; a found row only its place in the results.
  _row(t, found = null) {
    const row = el("button", "row");
    row.type = "button";
    const current = found == null && t.index === this._queue.current;
    if (current) row.classList.add("current");
    const thumb = el("div", "thumb");
    if (t.thumbnail) {
      const img = el("img");
      img.loading = "lazy";
      img.alt = "";
      img.src = t.thumbnail;
      thumb.append(img);
    } else thumb.append(icon("mdi:music-note"));
    const words = el("div", "row-words");
    words.append(el("div", "row-title", t.title));
    const sub = [t.artist, t.duration_s ? clock(t.duration_s) : ""].filter(Boolean).join(" · ");
    words.append(el("div", "row-sub", sub));
    row.append(thumb, words);
    if (current) row.append(icon("mdi:equalizer"));
    row.onclick = () => (found == null ? this._call("play_media", { media_content_id: TRACK_URI + t.index, media_content_type: "music" }) : this._playFound(found));
    return row;
  }

  // ---- acts ----------------------------------------------------------------------------------

  _togglePlay() {
    const st = this._speaker();
    if (st?.state === "playing") this._call("media_pause");
    else this._call("media_play");
  }

  _showQueue() {
    this._search = IDLE;
    this._shown = PAGE;
    this.$list.scrollTop = 0;
    this._renderList();
  }

  async _find(text) {
    const query = text.trim();
    if (!query || this._search.phase === "searching") return;
    this.$search.blur();
    // A pasted playlist link plays that playlist instead of searching for its words.
    if (/[?&]list=[\w-]{10,}/.test(query)) {
      this.$search.value = "";
      this._showQueue();
      await this._call("play_media", { media_content_id: query, media_content_type: "playlist" });
      return;
    }
    const entity = this._selected;
    const asked = { phase: "searching", query, tracks: [], failed: [] };
    this._search = asked;
    this._renderList();
    let answer;
    try {
      const got = await this._hass.callWS({ type: "pytube_player/search", entity_id: entity, query });
      answer = { phase: "done", query, tracks: got.tracks || [], failed: got.failed || [] };
      if (answer.tracks.length) localStorage.setItem(RECENT_KEY, JSON.stringify([query, ...recents().filter((q) => q !== query)].slice(0, RECENT_MAX)));
    } catch (e) {
      answer = { phase: "done", query, tracks: [], failed: [query] };
    }
    if (this._search !== asked) return;
    this._search = answer;
    this._shown = PAGE;
    this.$list.scrollTop = 0;
    this._renderList();
  }

  async _playFound(index) {
    const tracks = this._search.tracks.map(({ video_id, title, artist, duration_s, thumbnail }) => ({ video_id, title, artist, duration_s, thumbnail }));
    this.$search.value = "";
    this._showQueue();
    await this._hass.callWS({ type: "pytube_player/play", entity_id: this._selected, tracks, index });
  }

  async _playPlaylist(p) {
    await this._call("shuffle_set", { shuffle: true });
    await this._call("play_media", { media_content_id: PLAYLIST_URI + p.id, media_content_type: "playlist" });
  }
}

const STYLE = `
:host { --pc-radius: 28px; --pc-tonal: color-mix(in srgb, var(--primary-color) 18%, var(--card-background-color, #1c1c1c)); }
[hidden] { display: none !important; }
ha-card { padding: 16px; display: flex; flex-direction: column; gap: 12px; overflow: hidden; }
button { font: inherit; color: inherit; border: 0; background: none; cursor: pointer; padding: 0; -webkit-tap-highlight-color: transparent; }
button:disabled { opacity: .38; cursor: default; }
button:focus-visible, input:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
ha-icon { --mdc-icon-size: 24px; display: inline-flex; }

.chips { display: flex; gap: 8px; overflow-x: auto; padding: 4px; margin: -4px; scrollbar-width: none; }
.chip { display: inline-flex; align-items: center; gap: 6px; height: 36px; padding: 0 16px; border-radius: 18px;
  border: 1px solid var(--divider-color); white-space: nowrap; font-weight: 500; }
.chip ha-icon { --mdc-icon-size: 18px; margin-left: -6px; }
.chip.selected { background: var(--pc-tonal); border-color: transparent; }

.now { position: relative; border-radius: var(--pc-radius); overflow: hidden; min-height: 240px; color: #fff;
  background: color-mix(in srgb, var(--primary-color) 55%, #000); }
.now.empty { min-height: 0; }
.art { position: absolute; inset: 0; background-size: cover; background-position: center; transform: scale(1.05); }
.scrim { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(0,0,0,.25) 0%, rgba(0,0,0,.45) 45%, rgba(0,0,0,.75) 100%); }
.body { position: relative; padding: 18px 20px 14px; display: flex; flex-direction: column; gap: 8px; }
.note { opacity: .9; }
.head { display: flex; gap: 12px; align-items: flex-end; }
.words { flex: 1; min-width: 0; }
.title { font-size: 22px; line-height: 28px; font-weight: 500; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.artist { font-size: 15px; line-height: 20px; opacity: .8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
.side { display: flex; flex-direction: column; gap: 12px; align-items: center; margin-top: -40px; }
.icon-btn { display: inline-flex; align-items: center; justify-content: center; border-radius: 50%; }
.round { width: 48px; height: 48px; background: rgba(255,255,255,.18); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); }
.round.big { position: relative; width: 64px; height: 64px; }
.round.big ha-icon { --mdc-icon-size: 32px; }
.round.busy ha-icon { visibility: hidden; }
.round.busy::after { content: ""; position: absolute; width: 28px; height: 28px; border-radius: 50%;
  border: 3px solid rgba(255,255,255,.35); border-top-color: #fff; animation: spin 0.9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.small { width: 48px; height: 48px; opacity: .72; }
.small.on { opacity: 1; }
.small:not(:disabled):hover { background: rgba(255,255,255,.1); }
.now.empty .seek-row, .now.empty .times, .now.empty .transport, .now.empty .note { display: none; }
.now.empty .side { margin-top: 0; }
.now.empty .title { font-size: 18px; }

.seek-row { margin-top: 6px; }
.seek { -webkit-appearance: none; appearance: none; width: 100%; height: 24px; background: transparent; margin: 0; }
.seek::-webkit-slider-runnable-track { height: 4px; border-radius: 2px;
  background: linear-gradient(90deg, #fff var(--fill, 0%), rgba(255,255,255,.3) var(--fill, 0%)); }
.seek::-moz-range-track { height: 4px; border-radius: 2px; background: rgba(255,255,255,.3); }
.seek::-moz-range-progress { height: 4px; border-radius: 2px; background: #fff; }
.seek::-webkit-slider-thumb { -webkit-appearance: none; width: 18px; height: 18px; border-radius: 50%; background: #fff; margin-top: -7px; }
.seek::-moz-range-thumb { width: 18px; height: 18px; border: 0; border-radius: 50%; background: #fff; }
.seek:disabled { opacity: .4; }
.times { display: flex; justify-content: space-between; font-size: 13px; opacity: .85; font-variant-numeric: tabular-nums; margin-top: -4px; }
.transport { display: flex; justify-content: space-between; margin: 0 -8px; }
.error { font-size: 13px; background: rgba(0,0,0,.35); border-radius: 12px; padding: 8px 12px; }

.volume { position: relative; display: block; height: 64px; border-radius: 32px; overflow: hidden;
  background: var(--secondary-background-color, rgba(127,127,127,.15)); }
.volume .fill { position: absolute; inset: 0 auto 0 0; background: var(--pc-tonal); transition: width .12s; }
.volume .face { position: absolute; inset: 0; display: flex; align-items: center; gap: 12px; padding: 0 24px; pointer-events: none; font-size: 17px; }
.volume input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; margin: 0; cursor: pointer; }
.volume.disabled { opacity: .5; }

.section { font-size: 15px; font-weight: 500; color: var(--secondary-text-color); margin: 8px 4px -4px; }
.shelf { display: flex; gap: 12px; overflow-x: auto; padding: 4px; margin: -4px; scrollbar-width: none; }
.tile { flex: 0 0 96px; display: flex; flex-direction: column; gap: 6px; text-align: left; }
.tile-face { width: 96px; height: 96px; border-radius: 20px; display: flex; align-items: center; justify-content: center;
  background: var(--secondary-background-color, rgba(127,127,127,.15)); transition: border-radius .2s; }
.tile-face ha-icon { --mdc-icon-size: 36px; }
.tile.active .tile-face { background: var(--pc-tonal); border-radius: 32px; color: var(--primary-color); }
.tile-name { font-size: 14px; font-weight: 500; padding-left: 2px; }
.shelf-head { display: flex; align-items: center; justify-content: space-between; }
.edit-toggle { width: 40px; height: 40px; margin: -8px -4px -8px 0; color: var(--secondary-text-color); }
.edit-toggle ha-icon { --mdc-icon-size: 20px; }
.editor { display: flex; flex-direction: column; gap: 8px; }
.edit-row { display: flex; align-items: center; gap: 10px; padding: 6px 4px; border-radius: 16px; background: var(--card-background-color); }
.edit-row.dragging { position: relative; z-index: 1; box-shadow: 0 4px 16px rgba(0,0,0,.25); }
.handle { flex: 0 0 40px; height: 48px; cursor: grab; color: var(--secondary-text-color); }
.edit-face { flex: 0 0 48px; height: 48px; border-radius: 14px; display: flex; align-items: center; justify-content: center;
  background: var(--secondary-background-color, rgba(127,127,127,.15)); }
.add-row { display: flex; align-items: center; gap: 12px; height: 52px; padding: 0 16px; border-radius: 26px;
  border: 1px dashed var(--divider-color); color: var(--primary-color); font-weight: 500; }
.field { display: flex; flex-direction: column; gap: 6px; }
.field-label { font-size: 13px; color: var(--secondary-text-color); padding-left: 4px; }
.text { height: 48px; padding: 0 16px; border-radius: 14px; border: 1px solid var(--divider-color); outline: 0;
  background: transparent; color: var(--primary-text-color); font: inherit; font-size: 16px; min-width: 0; }
.text:focus { border-color: var(--primary-color); }
.icon-row, .link-line { display: flex; align-items: center; gap: 8px; }
.icon-row .text, .link-line .text { flex: 1; }
.links { display: flex; flex-direction: column; gap: 8px; }
.link-line .small { opacity: 1; color: var(--secondary-text-color); }
.chips.wrap { flex-wrap: wrap; overflow: visible; }
.text-btn { align-self: flex-start; height: 40px; padding: 0 12px; border-radius: 20px; color: var(--primary-color); font-weight: 500; }
.text-btn.danger { color: var(--error-color, #db4437); }
.filled { height: 40px; padding: 0 24px; border-radius: 20px; background: var(--primary-color); color: var(--text-primary-color, #fff); font-weight: 500; }
.form-actions { display: flex; align-items: center; gap: 8px; margin-top: 4px; }
.grow { flex: 1; }
.small-hint { padding: 0 4px; font-size: 13px; }

.search-row { display: flex; gap: 8px; align-items: center; }
.find { flex: 0 0 52px; height: 52px; background: var(--primary-color); color: var(--text-primary-color, #fff); }
.find:disabled { background: var(--secondary-background-color, rgba(127,127,127,.15)); color: var(--secondary-text-color); opacity: 1; }
.recents { display: flex; gap: 8px; overflow-x: auto; padding: 4px; margin: -8px -4px -4px; scrollbar-width: none; }
.chip.recent { height: 32px; font-weight: 400; color: var(--secondary-text-color); }
.list-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.list-title span { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.back { flex: 0 0 auto; white-space: nowrap; color: var(--primary-color); font-size: 14px; font-weight: 500; padding: 4px 8px; }
.hint.error-hint { color: var(--error-color, #db4437); padding-top: 4px; }
.search { flex: 1; min-width: 0; display: flex; align-items: center; gap: 10px; height: 52px; padding: 0 8px 0 18px; border-radius: 26px;
  background: var(--secondary-background-color, rgba(127,127,127,.15)); color: var(--secondary-text-color); }
.search input { flex: 1; min-width: 0; height: 100%; border: 0; outline: 0; background: transparent; color: var(--primary-text-color); font: inherit; font-size: 16px; }
.search input::-webkit-search-cancel-button { display: none; }
.clear { opacity: 1; }

.list { display: flex; flex-direction: column; margin: 0 -8px; max-height: min(60vh, 540px); overflow-y: auto;
  overscroll-behavior: contain; scrollbar-width: thin; }
.row { flex: 0 0 auto; display: flex; align-items: center; gap: 14px; padding: 8px; border-radius: 16px; text-align: left; min-height: 64px; }
.row:hover { background: rgba(127,127,127,.08); }
.row.current { background: var(--pc-tonal); }
.row.current > ha-icon { color: var(--primary-color); margin-right: 6px; }
.thumb { flex: 0 0 56px; height: 56px; border-radius: 10px; overflow: hidden; display: flex; align-items: center; justify-content: center;
  background: var(--secondary-background-color, rgba(127,127,127,.15)); }
.thumb img { width: 100%; height: 100%; object-fit: cover; }
.row-words { flex: 1; min-width: 0; }
.row-title { font-size: 16px; line-height: 22px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.row-sub { font-size: 14px; line-height: 20px; color: var(--secondary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hint { padding: 16px 8px; color: var(--secondary-text-color); }
.more { height: 1px; }
`;

customElements.define("pytube-player-card", PytubePlayerCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "pytube-player-card",
  name: "Pytube Player",
  description: "Playlists, a song search, the queue, and the controls of every pytube_player speaker.",
});
