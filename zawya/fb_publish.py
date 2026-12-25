# Publishes every pending job in zawya/fb-queue/*.json as a Reel on the Zawya Facebook Page,
# always with Meta's own AI-content label on (is_ai_generated). Standard library only.
# Job: {"video": "zawya/x.mp4", "cover": "zawya/x-cover.jpg", "caption": "...",
#       "publish_at": "2026-12-26T13:30:00+03:00"}
# Results go to zawya/fb-done/<job>.json. zawya/fb-status.json says whether the token works.
import datetime as dt, glob, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, uuid

V = 'v27.0'
GRAPH = os.environ.get('GRAPH_BASE', 'https://graph.facebook.com') + '/' + V
RUP = os.environ.get('RUPLOAD_BASE', 'https://rupload.facebook.com') + '/video-upload/' + V
TOKEN = os.environ.get('ZAWYA_FB_PAGE_TOKEN', '').strip()
MUST = 'زاوية'                      # the Page name must contain this: never Hakawi
MAX_SECONDS = 90.0
POLL = float(os.environ.get('POLL_SECONDS', '10'))
AI_WORDS = re.compile(r'(?<![A-Za-z])AI(?![A-Za-z])|ذكاء\s*(ال)?[إاأ]?صطناعي|الذكاء\s*الاصطناعي|artificial intelligence', re.I)
Q, D, S = 'zawya/fb-queue', 'zawya/fb-done', 'zawya/fb-status.json'
now = lambda: dt.datetime.now(dt.timezone.utc)


def clean(text):
    return str(text).replace(TOKEN, '***') if TOKEN else str(text)


def call(url, data=None, headers=None, timeout=900):
    h = {'Authorization': 'OAuth ' + TOKEN, **(headers or {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
            return json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        raise RuntimeError(clean(f'HTTP {e.code}: ' + e.read().decode('utf-8', 'replace')[:600]))


def post(path, **p):
    return call(f'{GRAPH}/{path}', urllib.parse.urlencode(p).encode())


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def push(msg):
    if os.environ.get('NO_GIT'):
        return
    run = lambda *a: subprocess.run(['git', *a], check=True)
    run('add', '-A', '--', 'zawya')   # files left out by sparse checkout stay untouched
    if subprocess.run(['git', 'diff', '--cached', '--quiet']).returncode == 0:
        return
    run('commit', '-q', '-m', msg)
    for i in range(5):
        if subprocess.run(['git', 'push', '-q', 'origin', 'HEAD:media']).returncode == 0:
            return
        time.sleep(3 * (i + 1))
        run('pull', '-q', '--rebase', 'origin', 'media')
    raise RuntimeError('could not push the results')


def set_cover(vid, path):
    b = uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="is_preferred"\r\n\r\ntrue\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="source"; filename="cover.jpg"\r\n'
            'Content-Type: image/jpeg\r\n\r\n').encode() + open(path, 'rb').read() + f'\r\n--{b}--\r\n'.encode()
    call(f'{GRAPH}/{vid}/thumbnails', body, {'Content-Type': 'multipart/form-data; boundary=' + b})


def status(vid):
    return call(f'{GRAPH}/{vid}?fields=status').get('status', {})


def wait(vid, minutes, done):
    end = time.time() + minutes * 60
    while True:
        s = status(vid)
        if s.get('video_status') in ('error', 'upload_failed', 'expired') or \
           any((s.get(k) or {}).get('status') == 'error' for k in ('uploading_phase', 'processing_phase', 'publishing_phase')):
            raise RuntimeError('Facebook refused the video: ' + json.dumps(s, ensure_ascii=False)[:600])
        if done(s):
            return s
        if time.time() > end:
            return None
        time.sleep(POLL)


def check(job):
    for k in ('video', 'cover'):
        if not os.path.isfile(job.get(k, '')):
            raise ValueError(f'{k} file is missing: {job.get(k)}')
        if not job[k].startswith('zawya/') or '..' in job[k]:
            raise ValueError(f'{k} is not a Zawya file: {job[k]}')
    if not job.get('caption', '').strip():
        raise ValueError('caption is empty')
    if AI_WORDS.search(job['caption']):
        raise ValueError('the caption mentions AI, which the owner does not allow')
    sec = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                         '-of', 'csv=p=0', job['video']]))
    if not 3 <= sec <= MAX_SECONDS:
        raise ValueError(f'video is {sec:.1f}s: Reels publishing takes 3 to 90 seconds')


def publish(page, name, job):
    done = f'{D}/{name}'
    at = dt.datetime.fromisoformat(job['publish_at'])
    if at.tzinfo is None:
        raise ValueError('publish_at needs an offset such as +03:00')
    if at < now() - dt.timedelta(hours=3):
        raise ValueError('its time passed more than 3 hours ago, so it was not published')
    vid = post(f'{page}/video_reels', upload_phase='start')['video_id']
    with open(job['video'], 'rb') as f:
        data = f.read()
    r = call(f'{RUP}/{vid}', data, {'offset': '0', 'file_size': str(len(data)), 'Content-Type': 'application/octet-stream'})
    if not r.get('success'):
        raise RuntimeError('upload failed: ' + json.dumps(r))
    p = dict(upload_phase='finish', video_id=vid, description=job['caption'], is_ai_generated='true')
    if at > now() + dt.timedelta(minutes=15):
        p.update(video_state='SCHEDULED', scheduled_publish_time=str(int(at.timestamp())))
    else:
        p.update(video_state='PUBLISHED')
    # On record before the last call: a re-run can never publish the same reel twice.
    job.update(video_id=vid, state=p['video_state'], status='finishing', ai_label=True)
    save(done, job)
    os.remove(f'{Q}/{name}')
    push(f'zawya: facebook {name} finishing')
    r = post(f'{page}/video_reels', **p)
    if not r.get('success'):
        raise RuntimeError('finish failed: ' + json.dumps(r))
    job['status'] = 'accepted'
    try:
        set_cover(vid, job['cover'])
        job['cover_set'] = True
    except Exception as e:          # the cover is also the video's first half second
        job['cover_set'] = clean(e)[:300]
    want = 'scheduled' if p['video_state'] == 'SCHEDULED' else 'published'
    s = wait(vid, 15, lambda s: (s.get('publishing_phase') or {}).get('publish_status') in (want, 'published')
             or (s.get('publishing_phase') or {}).get('status') == 'complete')
    job['status'] = want if s else 'accepted, still processing'
    job['url'] = f'https://www.facebook.com/reel/{vid}'


def main():
    if not TOKEN:
        save(S, {'ok': False, 'why': 'secret ZAWYA_FB_PAGE_TOKEN is missing', 'checked': now().isoformat()})
        push('zawya: facebook status')
        sys.exit('Secret ZAWYA_FB_PAGE_TOKEN is missing')
    try:
        is_zawya = lambda n: MUST in n or 'zawya' in n.lower()
        me = call(f'{GRAPH}/me?fields=id,name')
        if not is_zawya(me.get('name', '')):
            # Maybe the owner's own (user) token: take the Zawya Page's token from it.
            try:
                pages = call(f'{GRAPH}/me/accounts?fields=id,name,access_token&limit=100').get('data', [])
            except RuntimeError:
                pages = []
            pages = [p for p in pages if is_zawya(p.get('name', '')) and p.get('access_token')]
            if len(pages) != 1:
                raise RuntimeError(f"token belongs to «{me.get('name')}» and gives {len(pages)} Zawya Pages")
            globals()['TOKEN'] = pages[0]['access_token']
            print('::add-mask::' + TOKEN)
            me = {'id': pages[0]['id'], 'name': pages[0]['name']}
    except Exception as e:
        save(S, {'ok': False, 'why': clean(e), 'checked': now().isoformat()})
        push('zawya: facebook status')
        sys.exit(clean(e))
    print('Page:', me['name'], me['id'])
    save(S, {'ok': True, 'page': me['name'], 'page_id': me['id'], 'checked': now().isoformat()})
    failed = False
    for jf in sorted(glob.glob(f'{Q}/*.json')):
        name, job = os.path.basename(jf), {}
        try:
            if os.path.exists(f'{D}/{name}'):
                raise ValueError('a job with this name was already handled')
            job = json.load(open(jf, encoding='utf-8'))
            check(job)
            publish(me['id'], name, job)
            print('OK', name, job['status'], job['url'], 'cover:', job['cover_set'])
        except Exception as e:
            failed = True
            job.update(status='error', error=clean(e))
            print('FAIL', name, clean(e))
            out = f'{D}/{name}'
            if os.path.exists(jf) and os.path.exists(out):
                out = f'{D}/{name[:-5]}-refused-{int(time.time())}.json'
            save(out, job)
            if os.path.exists(jf):
                os.remove(jf)
        save(f'{D}/{name}', job) if job.get('status') != 'error' else None
        push(f"zawya: facebook {name} {job.get('status')}")
    push('zawya: facebook status')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
