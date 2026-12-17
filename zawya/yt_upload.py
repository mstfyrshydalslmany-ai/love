# Uploads every pending job in zawya/yt-queue/*.json to the Zawya YouTube channel.
# Job: {"video": "zawya/x.mp4", "cover": "zawya/x-cover.jpg", "title": "...", "description": "...",
#       "tags": [...], "publish_at": "2026-12-17T20:30:00+03:00"}
import glob, json, os, shutil, sys, datetime
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

creds = Credentials(None, refresh_token=os.environ['YT_REFRESH_TOKEN'], token_uri='https://oauth2.googleapis.com/token',
                    client_id=os.environ['YT_CLIENT_ID'], client_secret=os.environ['YT_CLIENT_SECRET'],
                    scopes=['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube'])
yt = build('youtube', 'v3', credentials=creds)
me = yt.channels().list(part='id,snippet', mine=True).execute()['items'][0]
want = os.environ.get('ZAWYA_CHANNEL_ID')
if want and me['id'] != want:
    sys.exit(f"Refusing: token belongs to {me['snippet']['title']} ({me['id']}), not Zawya")
os.makedirs('zawya/yt-done', exist_ok=True)
failed = False
for jf in sorted(glob.glob('zawya/yt-queue/*.json')):
    job = json.load(open(jf, encoding='utf-8'))
    try:
        status = {'privacyStatus': 'public', 'selfDeclaredMadeForKids': False}
        if job.get('publish_at'):
            t = datetime.datetime.fromisoformat(job['publish_at'])
            if t > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5):
                status = {'privacyStatus': 'private', 'publishAt': t.astimezone(datetime.timezone.utc).isoformat().replace('+00:00', 'Z'),
                          'selfDeclaredMadeForKids': False}
        body = {'snippet': {'title': job['title'][:100], 'description': job.get('description', ''), 'tags': job.get('tags', []),
                            'categoryId': '26', 'defaultLanguage': 'ar'}, 'status': status}
        req = yt.videos().insert(part='snippet,status', body=body, media_body=MediaFileUpload(job['video'], resumable=True, chunksize=8 << 20))
        res = None
        while res is None:
            _, res = req.next_chunk()
        vid = res['id']; job['youtube_id'] = vid; job['url'] = f'https://youtube.com/shorts/{vid}'
        if job.get('cover'):
            try: yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(job['cover'])).execute(); job['thumbnail'] = 'set'
            except Exception as e: job['thumbnail'] = f'failed: {e}'
        job['status'] = 'uploaded'
        print('OK', jf, vid)
    except Exception as e:
        job['status'] = f'error: {e}'; failed = True
        print('FAIL', jf, e)
    json.dump(job, open(jf.replace('yt-queue', 'yt-done'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if job['status'] == 'uploaded': os.remove(jf)
sys.exit(1 if failed else 0)
