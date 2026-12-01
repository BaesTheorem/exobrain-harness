// ==UserScript==
// @name         TikTok without the feed
// @description  Sends every TikTok feed, profile, video, search and LIVE page to TikTok Studio, so the site works as an upload, comments and analytics tool only.
// @version      1.0
// @match        *://www.tiktok.com/*
// @match        *://m.tiktok.com/*
// @match        *://vm.tiktok.com/*
// @match        *://vt.tiktok.com/*
// @run-at       document-start
// @grant        none
// ==/UserScript==

// Same install path as youtube-no-shorts: the Userscripts Safari extension on
// iPhone and Mac. Only these paths stay open; everything else (/, /foryou,
// /following, /explore, /@user, /@user/video/..., /search, /tag, /live) goes
// to Studio. TikTok is a single-page app, so in-app navigation is checked too.
(function () {
  "use strict";
  var STUDIO = "https://www.tiktok.com/tiktokstudio";
  var OPEN = [
    /^\/tiktokstudio(\/|$)/,
    /^\/upload(\/|$)/,
    /^\/login(\/|$)/,
    /^\/signup(\/|$)/,
    /^\/auth(\/|$)/,
    /^\/passport(\/|$)/,
    /^\/legal(\/|$)/,
    /^\/logout(\/|$)/,
  ];

  function check() {
    var onWww = location.hostname === "www.tiktok.com";
    var path = location.pathname;
    if (onWww && OPEN.some(function (re) { return re.test(path); })) return;
    location.replace(STUDIO);
  }

  check();
  ["pushState", "replaceState"].forEach(function (name) {
    var original = history[name];
    history[name] = function () {
      var result = original.apply(this, arguments);
      check();
      return result;
    };
  });
  window.addEventListener("popstate", check);
})();
