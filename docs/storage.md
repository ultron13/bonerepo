# Where files are kept

Test plans on their way to a generator, and the raw results and logs that come back,
are kept in object storage. `PLIMSOLL_STORAGE` says whose. Everything else is in
PostgreSQL, and does not care.

| | `PLIMSOLL_STORAGE` | Also set | Tried on |
| --- | --- | --- | --- |
| Amazon S3 | `s3` | `PLIMSOLL_S3_REGION` | Stores that speak its protocol |
| MinIO, SeaweedFS, Ceph, R2 and the like | `s3` | `PLIMSOLL_S3_ENDPOINT`, `PLIMSOLL_S3_ACCESS_KEY`, `PLIMSOLL_S3_SECRET_KEY` | SeaweedFS, in every CI run |
| Azure Blob Storage | `azure` | `PLIMSOLL_AZURE_ACCOUNT_URL` | Microsoft's emulator, in every CI run |
| Google Cloud Storage | `gcs` | nothing | An emulator that does not check signatures, in every CI run |

`PLIMSOLL_STORAGE_BUCKET` is the bucket, or in Azure the container. It is
`plimsoll-artifacts` unless you say otherwise. In the Helm chart these are under
`storage`.

**None of the three has been tried against the cloud itself yet.** That needs an
account with each. The first run on a new one is the time to watch.

## Without a key

Each cloud can give the pods an identity, so that there is no key to store or to
leak. Leave the key settings out, and name the identity in the chart's
`serviceAccounts`. It needs:

- **Amazon:** `s3:GetObject`, `s3:PutObject` and `s3:ListBucket` on the bucket. To
  create it and have old files expire, also `s3:CreateBucket` and
  `s3:PutLifecycleConfiguration`.
- **Azure:** the role *Storage Blob Data Contributor*, on the **storage account** and
  not only the container, because signing addresses is asked of the account.
- **Google:** *Storage Object User* on the bucket, and *Service Account Token
  Creator* on itself, to sign addresses. To have old files expire, also a role with
  `storage.buckets.get` and `storage.buckets.update`.

With Azure you can use the account's key instead, as `PLIMSOLL_AZURE_ACCOUNT_KEY`
(`azureAccountKey` in the chart's secret).

## The bucket

- **Google:** create it yourself. Where a bucket is kept is settled when it is made,
  and results may not be allowed to leave a country.
- **Amazon and Azure:** it is created if it is missing and the identity may do so.

## How long files are kept

`PLIMSOLL_ARTIFACT_RETENTION_DAYS`, ninety by default; zero keeps them for ever. At
Amazon and Google it becomes a rule on the bucket. At Google, a bucket that already
has a rule that deletes is left as it is. Azure keeps such rules on the whole
account, so there the worker deletes old files itself, hourly.

## What has to reach it

- The API and the worker.
- Every generator. They get addresses signed for one file, never a key. In the
  chart, open the way with `generators.objectStoreEgress`, on the store's port.
- Browsers, to download a result.

One file can be up to 5 GB, which is about as much as each store takes in one piece.
A larger raw result is not uploaded, and the run says so.

## Moving to another cloud

With nothing running: copy the files out and in again, then change the settings.

```bash
python -m plimsoll_api.objects export /mnt/files   # with the old settings
python -m plimsoll_api.objects import /mnt/files   # with the new ones
```

Move the database with `pg_dump`, and bring `PLIMSOLL_CREDENTIAL_KEY` with it:
stored secrets cannot be read without it.

## Trying it here

`make dev`, then `make storage-test`. It runs load tests with their files in the
emulators of Azure and Google, and puts the stack back as it was.
