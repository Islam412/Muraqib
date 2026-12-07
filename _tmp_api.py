# quick API smoke test with TestClient
from fastapi.testclient import TestClient
from app.main import app
from pathlib import Path
client = TestClient(app)
p = Path(r"C:\Users\lyvoo\OneDrive\Desktop\work\alaa.xlsx")
with p.open('rb') as f:
    r = client.post('/api/link-jobs', files={'excel': ('alaa.xlsx', f, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}, data={'limit':'1','use_ai':'false'})
print(r.status_code, r.json())
job_id = r.json()['job_id']
# run is background task in app; TestClient executes background tasks after response
r2 = client.get(f'/api/link-jobs/{job_id}')
print(r2.status_code, r2.json()['status'], r2.json()['summary'].get('processed'))
r3 = client.get(f'/api/link-jobs/{job_id}/rows')
print(r3.status_code, len(r3.json()['rows']))
row = r3.json()['rows'][0]
print(row['sku'], row['status'], len(row['downloaded_images']), (row['downloaded_images'][0]['name'] if row['downloaded_images'] else None))
