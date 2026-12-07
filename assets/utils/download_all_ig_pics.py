import os
from instagrapi import Client
import json
import time
import requests
import pathlib
import subprocess
SCRIPT_DIR = pathlib.Path(__file__).parent.resolve()
REPO_DIR = str((SCRIPT_DIR / "../..").resolve())  # repo root (assets/utils -> root)

#pip install --upgrade instagrapi

print("🚀 Starting Instagram image downloader...")

##### CONFIGS #####
DEST_ROOT = str((SCRIPT_DIR / "../images").resolve())  # Ensure DEST_ROOT is relative to the script location
MEDIA_FOLDER = "instagram"
METADATA_FILE = "instagram.json"
SECRETS_FILE = "secrets"
GIT_BRANCH = "master"
###################


def git(*args):
    # Always run git inside the repo, regardless of the cwd (cron starts in $HOME)
    subprocess.run(["git", *args], cwd=REPO_DIR, check=True)


################ GIT SYNC ####################
# Force pull: make the local repo exactly match origin before touching anything
try:
    git("fetch", "origin")
    git("reset", "--hard", f"origin/{GIT_BRANCH}")
    print(f"⬇️ Synced with origin/{GIT_BRANCH}")
except Exception as e:
    print(f"⚠️ Error during force pull: {e}")
    raise SystemExit(1)


################ CREDENTIALS ################
def read_secrets(filepath=SECRETS_FILE):
    filepath = os.path.join(SCRIPT_DIR, filepath)
    creds = {}
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "=" in line and not line.startswith("#"):
                key, val = line.split("=", 1)
                creds[key.strip()] = val.strip()
    return creds

secrets = read_secrets()

USERNAME = secrets.get("USERNAME")
PASSWORD = secrets.get("PASSWORD")

if not USERNAME or not PASSWORD:
    raise ValueError("USERNAME or PASSWORD missing in secrets file")


#################### INIT ####################

print(f"🔐 Logging in with user {USERNAME}")
cl = Client()
cl.login(USERNAME, PASSWORD)
user_id = cl.user_id_from_username(USERNAME)

MEDIA_FOLDER_FULL = os.path.join(DEST_ROOT, MEDIA_FOLDER)
METADATA_FILE_FULL = os.path.join(MEDIA_FOLDER_FULL, METADATA_FILE)

if not os.path.exists(DEST_ROOT):
    raise FileNotFoundError(f"Destination root directory '{DEST_ROOT}' does not exist.")


os.makedirs(MEDIA_FOLDER_FULL, exist_ok=True)


################### FETCH ####################

print(f"📥 Fetching media list")
all_medias = []
max_pages = 100  # safety limit to avoid infinite loops (adjust if needed)
amount_per_page = 50  # max allowed is 50
end_cursor = None

for _ in range(max_pages):
    medias = cl.user_medias_paginated(user_id, amount_per_page, end_cursor=end_cursor)
    if not medias or not medias[0]:
        break
    all_medias.extend(medias[0])
    end_cursor = medias[1]
    if not end_cursor:
        break
    time.sleep(1)  # to avoid rate-limiting


################## DOWNLOAD ##################

# Load existing metadata (pk keys)
if os.path.exists(METADATA_FILE_FULL):
    with open(METADATA_FILE_FULL, "r", encoding="utf-8") as f:
        metadata_summary = json.load(f)
else:
    metadata_summary = []

metadata_by_pk = {item["pk"]: item for item in metadata_summary}

print(f"ℹ️ Fetched {len(all_medias)} total posts from Instagram.")
new_downloads = 0

# Download images and build metadata summary
for media in all_medias:
    pk = str(media.pk)

    # Skip if already in metadata (assumed downloaded)
    if pk in metadata_by_pk:
        print(f"⏭️ Skipping already downloaded post {pk}")
        continue

    image_candidates = []
    if media.resources:
        for resource in media.resources:
            url = str(resource.thumbnail_url or resource.image_versions2.candidates[0].url)
            image_candidates.append(url)
    else:
        url = str(media.thumbnail_url or media.image_versions2.candidates[0].url)
        image_candidates.append(url)

    all_ok = True
    for i, url in enumerate(image_candidates, 1):
        filename = f"{pk}__{i}.jpg"
        filepath = os.path.join(MEDIA_FOLDER_FULL, filename)
        try:
            r = requests.get(url, timeout=30)
            if r.ok:
                with open(filepath, 'wb') as f:
                    f.write(r.content)
                new_downloads += 1
                print(f"✅ Downloaded {filename}")
            else:
                all_ok = False
                print(f"❌ Failed to download {filename} (HTTP {r.status_code})")
        except Exception as e:
            all_ok = False
            print(f"⚠️ Error downloading {filename}: {e}")

    # Only record the post if every image downloaded, so failures get retried next run
    if not all_ok:
        print(f"↩️ Post {pk} incomplete, will retry next run")
        continue

    metadata_by_pk[pk] = {
        "pk": pk,
        "taken_at": media.taken_at.isoformat(),
        "location": media.location.name if media.location else None,
        "caption": media.caption_text or "",
        "images": [f"{pk}__{i}.jpg" for i in range(1, len(image_candidates) + 1)],
        "url": f"https://www.instagram.com/p/{media.code}/",
    }


#################### SAVE ####################

# Save summary metadata (sorted by taken_at descending - newest first)
metadata_list = list(metadata_by_pk.values())
metadata_list.sort(key=lambda x: x["taken_at"], reverse=True)

with open(METADATA_FILE_FULL, "w", encoding="utf-8") as f:
    json.dump(metadata_list, f, ensure_ascii=False, indent=4)

print(f"\n✅ Done. Images saved in '{MEDIA_FOLDER_FULL}', metadata saved in '{METADATA_FILE_FULL}'")
print(f"ℹ️ {new_downloads} new images downloaded.")


################ GIT PUSH ####################
if new_downloads > 0:
    try:
        git("add", MEDIA_FOLDER_FULL, METADATA_FILE_FULL)
        git("commit", "-m", "New Instagram posts")
        git("push", "origin", GIT_BRANCH)
        # deploy is a mirror of origin: overwrite it so it can never diverge
        git("push", "--force", "deploy", GIT_BRANCH)
        print("🚀 Changes pushed to origin and deploy.")
    except Exception as e:
        print(f"⚠️ Error during git push: {e}")
        raise SystemExit(1)
