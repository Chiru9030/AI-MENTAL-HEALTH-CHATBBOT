'use strict';

$(function () {
  var TOKEN_KEY = 'serenemind_v1_jwt';
  var mode = 'login';

  function getToken() {
    return window.localStorage.getItem(TOKEN_KEY) || '';
  }

  function setToken(token) {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_KEY);
    }
  }

  function apiFetch(url, options) {
    var opts = options || {};
    var headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    var tok = getToken();
    if (tok) {
      headers.Authorization = 'Bearer ' + tok;
    }
    return window.fetch(url, {
      method: opts.method || 'GET',
      headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) {
          var err = new Error(data.detail || 'Request failed (' + resp.status + ')');
          err.status = resp.status;
          throw err;
        }
        return data;
      });
    }).catch(function (err) {
      $('#mood-summary').text(err.message || 'Unable to load mood check-ins.');
    });
  }

  function appendChatBubble(role, text, meta) {
    var $feed = $('#chat-feed');
    var $bubble = $('<article>').addClass('msg').addClass(role === 'user' ? 'msg-user' : 'msg-bot');
    var $body = $('<p>').text(text);
    $bubble.append($body);
    if (meta) {
      var $meta = $('<small>').addClass('msg-meta').text(meta);
      $bubble.append($meta);
    }
    $feed.append($bubble);
    $feed.scrollTop($feed[0].scrollHeight);
  }

  function refreshReady() {
    apiFetch('/readyz').then(function (d) {
      $('#status-pill').text('Ready • ' + (d.ai_mode || 'cbt')).removeClass('pill-muted').addClass('pill-ok');
    }).catch(function () {
      $('#status-pill').text('Degraded').removeClass('pill-ok').addClass('pill-muted');
    });
  }

  function loadSessionData() {
    apiFetch('/api/history').then(function (data) {
      var $feed = $('#chat-feed').empty();
      if (!data.history || data.history.length === 0) {
        appendChatBubble('bot', 'Welcome back. Your journal & conversation history are encrypted at rest.', 'SereneMind V1');
        return;
      }
      data.history.forEach(function (turn) {
        appendChatBubble('user', turn.user_message, 'You');
        appendChatBubble('bot', turn.bot_response, turn.emotion + ' • ' + turn.source);
      });
    }).catch(function () {
      setToken('');
      showAuth();
    });

    apiFetch('/api/moods').then(function (data) {
      var avg = data.summary && data.summary.average_mood !== null ? data.summary.average_mood : '-';
      $('#mood-summary').text('Check-ins: ' + (data.summary ? data.summary.count : 0) + ' • Avg Mood: ' + avg + '/10');
      var $list = $('#mood-list').empty();
      (data.checkins || []).forEach(function (item) {
        var $li = $('<li>').addClass('mood-item');
        var label = 'Mood ' + item.mood_score + '/10 • Anxiety ' + item.anxiety_score + '/10 • Energy ' + item.energy_score + '/10';
        $li.append($('<strong>').text(label));
        if (item.note) {
          $li.append($('<p>').text(item.note));
        }
        $list.append($li);
      });
    }).catch(function (err) {
      $('#mood-summary').text(err.message || 'Unable to load mood check-ins.');
    });
  }

  function showWorkspace() {
    $('#auth-card').addClass('hidden');
    $('#workspace').removeClass('hidden');
    $('#logout-btn').removeClass('hidden');
    loadSessionData();
  }

  function showAuth() {
    $('#workspace').addClass('hidden');
    $('#logout-btn').addClass('hidden');
    $('#auth-card').removeClass('hidden');
  }

  $('#tab-login').on('click', function () {
    mode = 'login';
    $('#tab-login').addClass('active');
    $('#tab-register').removeClass('active');
    $('#field-fullname').addClass('hidden');
    $('#auth-submit').text('Sign In');
    $('#auth-error').addClass('hidden').text('');
  });

  $('#tab-register').on('click', function () {
    mode = 'register';
    $('#tab-register').addClass('active');
    $('#tab-login').removeClass('active');
    $('#field-fullname').removeClass('hidden');
    $('#auth-submit').text('Create Private Account');
    $('#auth-error').addClass('hidden').text('');
  });

  $('#auth-form').on('submit', function (e) {
    e.preventDefault();
    $('#auth-error').addClass('hidden').text('');
    var url = mode === 'register' ? '/api/auth/register' : '/api/auth/login';
    var payload = {
      email: $('#email').val(),
      password: $('#password').val(),
    };
    if (mode === 'register') {
      payload.full_name = $('#full-name').val();
    }
    apiFetch(url, { method: 'POST', body: payload }).then(function (data) {
      setToken(data.token);
      showWorkspace();
    }).catch(function (err) {
      $('#auth-error').removeClass('hidden').text(err.message);
    });
  });

  $('#logout-btn').on('click', function () {
    setToken('');
    showAuth();
  });

  $('#chat-form').on('submit', function (e) {
    e.preventDefault();
    var msg = String($('#chat-input').val() || '').trim();
    if (!msg) return;
    $('#chat-error').addClass('hidden').text('');
    apiFetch('/api/chat', { method: 'POST', body: { message: msg } }).then(function (data) {
      appendChatBubble('user', msg, 'You');
      $('#chat-input').val('');
      appendChatBubble('bot', data.response, data.emotion + ' • ' + data.source);
      if (data.grounding_exercise) {
        $('#grounding-box').removeClass('hidden').text('Grounding Suggestion: ' + data.grounding_exercise);
      }
    }).catch(function (err) {
      $('#chat-error').removeClass('hidden').text(err.message);
    });
  });

  $('#clear-history-btn').on('click', function () {
    apiFetch('/api/history', { method: 'DELETE' }).then(function () {
      $('#chat-feed').empty();
      appendChatBubble('bot', 'Encrypted session history cleared.', 'SereneMind V1');
    }).catch(function (err) {
      $('#chat-error').removeClass('hidden').text(err.message || 'Failed to clear history');
    });
  });

  $('#mood-form').on('submit', function (e) {
    e.preventDefault();
    var tagsRaw = String($('#mood-tags').val() || '');
    var tags = tagsRaw.split(',').map(function (t) { return t.trim(); }).filter(Boolean);
    apiFetch('/api/moods', {
      method: 'POST',
      body: {
        mood_score: Number($('#mood-score').val()),
        anxiety_score: Number($('#anxiety-score').val()),
        energy_score: Number($('#energy-score').val()),
        tags: tags,
        note: String($('#mood-note').val() || ''),
      },
    }).then(function () {
      $('#mood-note').val('');
      $('#mood-tags').val('');
      loadSessionData();
    }).catch(function (err) {
      $('#mood-summary').text(err.message || 'Failed to save mood check-in');
    });
  });

  refreshReady();
  if (getToken()) {
    showWorkspace();
  }
});
