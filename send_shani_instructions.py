import subprocess
import json


def mm_post(channel_id: str, message: str):
    result = subprocess.run(
        [
            "curl",
            "-s",
            "-X",
            "POST",
            "-H",
            "Authorization: Bearer 8wUolgWisRqKq7ERvQ2n7xvYFT",
            "-H",
            "Content-Type: application/json",
            "-d",
            json.dumps({"channel_id": channel_id, "message": message}),
            "https://chat.nursebridge.app/api/v4/posts",
        ],
        capture_output=True,
        text=True,
    )
    resp = json.loads(result.stdout)
    if "id" in resp:
        print(f"Posted successfully: {resp['id']}")
    else:
        print(f"Error: {resp}")
    return resp


# DM Shani with instructions
mm_post(
    channel_id="hdbpk6x9zbgpxm6xqmby68o7pw",
    message="""📋 **Shani — Wet Test: Prep via API Only**

Hi Shani! We are testing the new prep submission system.

**For this session: DO NOT use Mattermost to submit prep. Use ONLY the API.**

---

**Sprint:** `2026-03-30T20-37-retention-exec-sprint`
**Goal:** Retention Exec Prep — UA expansion + monetization + planner

---

**Submit your 4 sections using this endpoint:**
```
POST https://morning-meeting-service-972463294798.us-central1.run.app/api/v1/sprints/2026-03-30T20-37-retention-exec-sprint/prep/<section>
```

**Headers:** `Content-Type: application/json`

---

**1. done** — What you shipped since last meeting
Min 2 items with github_issue, plain_english, impact, evidence.

**2. working_on** — What you will work on this sprint
Total hours ≤ 4h. Min 2 items with github_issue, deliverable, plain_english.

**3. messages** — Messages to teammates
Min 1 message referencing retention/FRA/agency.

**4. domain_assessment** — 80/20 health of FRA Platform / Agency Retention
You already have this started — fill it in with 3-5 issues_for_80_20.

---

**After you submit**, the system will audit your prep automatically and DM you feedback.

Start with `done` and `working_on` first. Report back when done! 🙌""",
)
