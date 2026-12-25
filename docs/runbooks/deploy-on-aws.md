# Deploy on AWS

**Use it when** you deploy StockPilot to AWS for the first time, call the deployed API, roll back a deployment, change the infrastructure or take it all down.

**You need** an AWS account, the AWS CLI (2.32 or later, for `aws login`), Terraform 1.17 or later, Docker and the repository's admin rights on GitHub. Everything runs in `us-east-2`. Commands assume `AWS_PROFILE=stockpilot` and a session from `aws login --profile stockpilot`; sessions expire after a few hours.

What gets created is described in the [README](../../README.md#deployment-on-aws) and in [`deploy/terraform`](../../deploy/terraform).

## First deployment

1. Create the Terraform state bucket and the image repository. Their own state stays on your machine, in `deploy/terraform/bootstrap/terraform.tfstate`: keep that file, or Terraform cannot delete them later.

   ```bash
   terraform -chdir=deploy/terraform/bootstrap init
   terraform -chdir=deploy/terraform/bootstrap apply
   ```

2. Push the first image by hand: the functions need it to exist, and the role CI deploys with does not exist yet. On an x86 machine, arm64 needs QEMU (lost on reboot). The repository does not let a tag be pushed twice, so the tag is the commit.

   ```bash
   docker run --privileged --rm tonistiigi/binfmt --install arm64
   repo=$(terraform -chdir=deploy/terraform/bootstrap output -raw repository_url)
   tag=$(git rev-parse --short=7 HEAD)
   aws ecr get-login-password --region us-east-2 | docker login --username AWS --password-stdin "${repo%%/*}"
   docker buildx build --platform linux/arm64 --target lambda --provenance=false --push -t "$repo:$tag" .
   ```

3. Give Terraform the image tag and the e-mail for the budget alerts. `terraform.tfvars` is ignored by Git.

   ```bash
   cp deploy/terraform/terraform.tfvars.example deploy/terraform/terraform.tfvars
   # edit it: image_tag = "<tag>", budget_email = "<your e-mail>"
   ```

4. Create everything else. Read the plan before applying it: Aurora is what costs money. It takes about 10 minutes.

   ```bash
   terraform -chdir=deploy/terraform init -backend-config="bucket=$(terraform -chdir=deploy/terraform/bootstrap output -raw state_bucket)"
   terraform -chdir=deploy/terraform plan -out=main.tfplan
   terraform -chdir=deploy/terraform apply main.tfplan
   ```

5. Put the Gemini key in Parameter Store. Terraform created the parameter with a placeholder and never sees the key.

   ```bash
   grep '^GOOGLE_API_KEY=' .env | cut -d= -f2- | tr -d '\n' | aws ssm put-parameter \
     --region us-east-2 --name /stockpilot/google-api-key --type SecureString \
     --overwrite --value file:///dev/stdin
   ```

6. Run the migrations and load the fictitious network, through the task function. The first call waits for Aurora to wake up.

   ```bash
   for task in migrate seed sync_dealer_locations; do
     aws lambda invoke --region us-east-2 --function-name stockpilot-task \
       --cli-binary-format raw-in-base64-out --cli-read-timeout 0 \
       --payload "{\"task\": \"$task\"}" /dev/stdout
   done
   ```

7. Let GitHub Actions deploy. In the repository, **Settings → Secrets and variables → Actions → Variables**, add `AWS_DEPLOY_ROLE_ARN` with the value of `terraform -chdir=deploy/terraform output -raw deploy_role_arn`.

## Every change after that

A push to `main` whose CI passes is deployed by [`deploy.yml`](../../.github/workflows/deploy.yml), in about 2 minutes: it builds the image on an arm runner, updates the task function, runs the migrations with it, then updates the agent and API functions and checks `/health`. To deploy `main` again, **Actions → Deploy → Run workflow**.

## Check

The API only answers requests signed with AWS credentials (SigV4, service `lambda`). With your session:

```bash
api=$(terraform -chdir=deploy/terraform output -raw api_url)
eval "$(aws configure export-credentials --profile stockpilot --format env)"   # temporary credentials, this shell only
curl --aws-sigv4 "aws:amz:us-east-2:lambda" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" \
  -H "x-amz-security-token: $AWS_SESSION_TOKEN" "${api}health"          # {"status":"ok","database":"ok"}
```

The Postman collection signs its requests when it gets the same credentials:

```bash
docker run --rm -v ./postman:/etc/newman postman/newman:6.1.3-alpine run stockpilot.postman_collection.json \
  --env-var "baseUrl=${api%/}" --env-var "awsAccessKeyId=$AWS_ACCESS_KEY_ID" \
  --env-var "awsSecretAccessKey=$AWS_SECRET_ACCESS_KEY" --env-var "awsSessionToken=$AWS_SESSION_TOKEN"
```

It creates its own model, dealers and units on every run, and they stay in the database.

Logs are in CloudWatch, one JSON line per event, kept 14 days:

```bash
aws logs tail /aws/lambda/stockpilot-task --since 1d --region us-east-2   # the 02:00 and 06:00 jobs
aws logs tail /aws/lambda/stockpilot-api --follow --region us-east-2
```

Aurora should be back at 0 ACU about 6 minutes after the last request. If it never is, something keeps a connection open:

```bash
aws cloudwatch get-metric-statistics --region us-east-2 --namespace AWS/RDS \
  --metric-name ServerlessDatabaseCapacity --dimensions Name=DBClusterIdentifier,Value=stockpilot \
  --start-time "$(date -u -d '-1 hour' +%FT%TZ)" --end-time "$(date -u +%FT%TZ)" \
  --period 300 --statistics Maximum --output table
```

## Roll back

ECR keeps the last 5 images. Point the three functions at an earlier one, the API last:

```bash
image="$(terraform -chdir=deploy/terraform/bootstrap output -raw repository_url):<earlier tag>"
for function in stockpilot-task stockpilot-agent stockpilot-api; do
  .github/scripts/update-function.sh "$function" "$image"
done
```

Migrations are not rolled back. Go back only to code that works with the current schema; otherwise fix forward with a new commit. The next push to `main` deploys again.

## Change the infrastructure

Edit `deploy/terraform`, then `plan` and `apply` as in step 4. CI never runs Terraform: a person reads every plan. The functions' image is not Terraform's: it sets only the first one, and the plan ignores the ones CI deploys.

## If it does not work

| Symptom | Cause and fix |
|---|---|
| `Your session has expired` | `aws login --profile stockpilot` again. |
| The deploy fails at `configure-aws-credentials`: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The token's subject does not match the deploy role's trust. CloudTrail shows the one GitHub sent: `aws cloudtrail lookup-events --region us-east-2 --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRoleWithWebIdentity --max-results 1`. Repositories created after 2026-07-15 include their owner and repository ids, which are `github_owner_id` and `github_repository_id` in Terraform. Also check the `AWS_DEPLOY_ROLE_ARN` variable. |
| `/health` answers 403 | The request is not signed, or not for service `lambda` in `us-east-2`. The caller also needs `lambda:InvokeFunctionUrl` and `lambda:InvokeFunction` on the API function. |
| A request takes about 20 seconds | Aurora was paused and is waking up. Functions wait up to 30 seconds for a connection (`DATABASE_CONNECT_TIMEOUT`). |
| The deploy fails at **Migrations** | `aws logs tail /aws/lambda/stockpilot-task --since 1h --region us-east-2`. The API and agent functions were not updated yet: they still run the previous image. |
| Agent runs fail with an authentication error from Gemini | The parameter still holds the placeholder (`aws ssm get-parameter --name /stockpilot/google-api-key --query Parameter.Version` answers 1): do step 5. Functions already running keep the value they read until Lambda replaces them. |
| `sync_dealer_locations` fails | Georef did not answer. See [An external API is down](external-api-down.md#run-the-location-sync-again). The job runs again at 02:00; until dealers have coordinates, the agent cannot compare distances. |
| `docker push` says the tag already exists | Tags cannot be pushed twice. The workflow reuses the image; by hand, deploy a new commit. |

## Take it all down

The free plan of this account ends on 2027-06-01, so take it down before then. Destroy the main configuration first, since its state lives in the bucket the bootstrap created. Destroying deletes the database, the functions, the images and the state.

```bash
terraform -chdir=deploy/terraform plan -destroy -out=destroy.tfplan
terraform -chdir=deploy/terraform apply destroy.tfplan
terraform -chdir=deploy/terraform/bootstrap destroy
```

Then check that nothing is left, and delete what is:

```bash
aws rds describe-db-clusters --region us-east-2 --query 'DBClusters[].DBClusterIdentifier'
aws rds describe-db-cluster-snapshots --region us-east-2 --query 'DBClusterSnapshots[].DBClusterSnapshotIdentifier'
aws lambda list-functions --region us-east-2 --query 'Functions[].FunctionName'
```

Finally remove the `AWS_DEPLOY_ROLE_ARN` variable from GitHub, and disable the Deploy workflow (**Actions → Deploy → ⋯ → Disable workflow**) so pushes to `main` stop trying.
