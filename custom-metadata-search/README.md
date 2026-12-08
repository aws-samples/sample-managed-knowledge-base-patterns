# Searchable metadata fields in Amazon Bedrock Managed Knowledge Base

This sample shows how searchable metadata fields in Amazon Bedrock Managed Knowledge Base let users find documents by attributes such as the author, the product model, or the project, even when those words never appear in the document text. You deploy a knowledge base of fictitious AnyCompany service reports with the AWS Cloud Development Kit (AWS CDK), measure a labeled set of questions with the `Retrieve` API from Python, make four metadata fields searchable with `UpdateKnowledgeBase`, and measure again. An optional web app does the same from a browser.

The sample is serverless from end to end. Managed Knowledge Base is a fully managed RAG service, so there is no vector store to provision, and the web app runs on an AWS Lambda Web Function behind Amazon CloudFront.

## How searchable metadata fields work

Each document in a managed knowledge base can carry custom metadata attributes. For an Amazon S3 data source, they are in a `.metadata.json` file next to the document. By default, retrieval matches a question against the document text only, so a question about an attribute that isn't in the text finds other documents.

Each custom metadata field has a `searchability` setting. When it is `ENABLED`, the knowledge base also matches each question against the values of that field and uses the matches to rank results:

1. Declare. You list the field in `metadataConfigurations` with its name, type (`STRING` or `STRING_LIST`), and searchability, on the console or with [UpdateKnowledgeBase](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent_UpdateKnowledgeBase.html).
2. Apply. The knowledge base changes to `UPDATING` and returns to `ACTIVE`. Documents that are already synced don't need another sync.
3. Match and rank. On each `Retrieve` or `AgenticRetrieveStream` request, matches in searchable fields count toward the ranking. The request itself doesn't change.

A searchable field ranks results. It isn't a filter and it isn't an authorization boundary: documents that don't match stay in the results, ranked lower. For a condition that must always hold, add a metadata filter, as [Step 7](#step-7-add-a-filter-for-a-hard-constraint) does. For the settings and limits of a field, see [MetadataConfiguration](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent_MetadataConfiguration.html) in the API reference.

`AWS::Bedrock::KnowledgeBase` has no property for `metadataConfigurations`, and `CreateKnowledgeBase` doesn't accept it. So the stack creates the knowledge base without searchable fields, and you set them afterward with a script or in the web app.

![Architecture of the sample: a developer deploys reports and metadata files to Amazon S3, a managed knowledge base syncs them, Python scripts search it and set the searchable metadata fields, and web app users reach a React app and an AWS Lambda Web Function through Amazon CloudFront after signing in with Amazon Cognito. The numbers match the steps below.](docs/images/architecture.png)

The numbers in the diagram are these steps:

1. `cdk deploy` uploads the 50 reports and their metadata files to an S3 bucket. It also creates the knowledge base, its S3 data source, and, unless you leave it out, the web app.
2. The S3 data source syncs each report together with the attributes from its metadata file.
3. The Python scripts send the labeled questions to the knowledge base with `Retrieve`, and ask through `AgenticRetrieveStream`.
4. `03_make_searchable.py` sets the searchable metadata fields with `UpdateKnowledgeBase`. From then on, the knowledge base also matches each question against the values of those fields.
5. A web app user signs in with Amazon Cognito managed login and receives an ID token.
6. The browser opens the web app through Amazon CloudFront and calls `/api/*` on the same origin with the ID token.
7. CloudFront serves the React app from a private S3 bucket.
8. CloudFront signs each `/api/*` request and sends it to the Lambda Web Function, whose endpoint accepts requests only from this distribution.
9. The server verifies the ID token, limits non-admin searches to the user's assigned department, and calls `Retrieve`, `AgenticRetrieveStream`, or, for an administrator, `UpdateKnowledgeBase`.

## What gets deployed

`cdk deploy` creates one AWS CloudFormation stack, `custom-metadata-search`. The first group of resources is always created. The second group is the web app, which you can leave out with `-c deployWebApp=false`.

| Resource                            | Details                                                                                                                                                                                                   |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Amazon S3 bucket                    | All four S3 Block Public Access settings on, ACLs turned off, SSE-S3 encryption with a bucket key, and a bucket policy that requires TLS. Holds the files in `data/reports/` under the `reports/` prefix. |
| IAM role for the knowledge base     | Trusts only `bedrock.amazonaws.com`, only for knowledge bases in your account. Allows only `s3:ListBucket` on the bucket and `s3:GetObject` on `reports/*`.                                               |
| Managed knowledge base              | `custom-metadata-search-kb`, of type `MANAGED`, with the managed embedding model and no searchable metadata fields                                                                                        |
| Data source                         | `custom-metadata-search-s3`, of type `MANAGED_KNOWLEDGE_BASE_CONNECTOR`. Reads only the `reports/` prefix. Document-level access control is off.                                                          |
| Ingestion job                       | Started by the deploy, and again by any deploy that changes the reports                                                                                                                                   |
| AWS Lambda functions and log groups | AWS CDK adds these to upload the files, start the ingestion job, and empty the buckets when you delete the stack. They run only during `cdk deploy` and `cdk destroy`.                                    |

| Web app resource               | Details                                                                                                                                                                                                                                                              |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Amazon CloudFront distribution | Serves the React app from a private S3 bucket and sends `/api/*` to the web function. Both origins use origin access control (OAC).                                                                                                                                  |
| AWS Lambda Web Function        | An HTTP server (Hono on Node.js 24) with an endpoint that uses IAM authorization. Its resource-based policy allows only this distribution to call it. Its code is in a second, versioned S3 bucket that AWS CDK manages. Its logs go to two log groups of the stack. |
| Amazon Cognito user pool       | Managed login with the authorization code flow and PKCE. Two demo users: an administrator and a member of the Quality department. Users can't sign themselves up.                                                                                                    |
| AWS Secrets Manager secret     | The generated password of the demo users                                                                                                                                                                                                                             |
| AWS Systems Manager parameter  | The ID of the app client, which the web function reads when it starts                                                                                                                                                                                                |

## Repository structure

```
.
├── infra/                       AWS CDK app (TypeScript)
│   ├── bin/app.ts               Context values and cdk-nag checks
│   ├── lib/custom-metadata-search-stack.ts
│   ├── lib/constructs/          Knowledge base, web function, hosting, and identity
│   ├── lib/nag-suppressions.ts  Each accepted cdk-nag finding, with its reason
│   ├── functions/               The Lambda function that sets the demo users' password
│   └── test/
├── scripts/
│   ├── 01_sync.py               Waits for the sync and checks its result
│   ├── 02_measure.py            Sends the labeled questions and counts the relevant results
│   ├── 03_make_searchable.py    Makes four metadata fields searchable
│   ├── 04_ask.py                Asks a question through agentic retrieval
│   ├── 05_filter.py             Sends a question with a metadata filter
│   └── common.py                Code that the scripts share
├── data/
│   ├── reports/                 50 reports and their metadata files
│   ├── questions.json           30 labeled questions
│   └── build_dataset.py         Generates the reports and the questions
├── backend/                     The API of the web app (TypeScript, Hono)
├── frontend/                    The web app (React, Cloudscape)
├── tests/                       Offline tests for the scripts and the dataset
└── docs/images/                 The architecture diagram and a screenshot
```

## Sample data

All names, companies, and numbers in the sample data are fictitious.

The knowledge base holds 50 short monthly service reports of AnyCompany Field Services. Their text is similar by design: an inspection count, one observation, and a plan for the next month. This is `report-02.txt`:

```text
Monthly service report. Technicians completed 33 scheduled inspections this month. Two units needed a seal replacement during routine checks. Next month the team will review the inspection checklist.
```

Nothing in the text says who wrote the report or which product it covers. Those facts are in `report-02.txt.metadata.json`:

| Attribute       | Type          | Values                                                           | In `report-02` |
| --------------- | ------------- | ---------------------------------------------------------------- | -------------- |
| `author`        | `STRING`      | 10 people, 5 reports each                                        | Mary Major     |
| `product_model` | `STRING`      | 5 models, 10 reports each                                        | XR-350         |
| `projects`      | `STRING_LIST` | 10 projects, 6 reports each. Ten reports belong to two projects. | Osprey         |
| `status`        | `STRING`      | approved, draft, archived                                        | draft          |
| `department`    | `STRING`      | Field Service, Quality, Research                                 | Field Service  |
| `doc_id`        | `STRING`      | One per report                                                   | DOC-1002       |

Two reports mention an attribute value of other reports in their text. `report-37`, written by Martha Rivera, says that Mary Major covered two site visits. `report-39`, about the XR-200, mentions an upgrade to the XR-350. They show how matches in the text and matches in a field rank together. The Quartz project is also known as the Plant 2 expansion, so its reports store both names in `projects`.

`data/questions.json` has 30 questions, each with the reports that are relevant to it:

| Group                                    | Questions | Example                                 |
| ---------------------------------------- | --------- | --------------------------------------- |
| Author                                   | 3         | reports written by Mary Major           |
| Product model                            | 3         | service report for the XR-350           |
| Project                                  | 3         | status of project Kestrel               |
| Status                                   | 3         | approved reports                        |
| Combination of attributes                | 3         | Richard Roe report on the XR-350        |
| Control, about the content of one report | 5         | which unit needed a bearing replacement |
| Different ways of asking                 | 10        | reports written by Major                |

The score of a question is the number of relevant reports in its first five results. A question with more than five relevant reports can score five at most, so the 15 questions that name an attribute can score 66 in total.

The files are generated by `data/build_dataset.py` and committed. To change the data, edit the lists in that script and run `uv run data/build_dataset.py`.

## Getting this sample

This sample lives in the [sample-managed-knowledge-base-patterns](https://github.com/aws-samples/sample-managed-knowledge-base-patterns) repository alongside other patterns that share no code with it. To get only this one, have Git fetch only this directory. With `--filter=blob:none`, the file contents of the other patterns are never downloaded.

```bash
# Clone the repository structure without any file contents
git clone --filter=blob:none --sparse \
  https://github.com/aws-samples/sample-managed-knowledge-base-patterns.git
cd sample-managed-knowledge-base-patterns

# Fetch only this sample
git sparse-checkout set custom-metadata-search
cd custom-metadata-search
```

Commands in this README run from the `custom-metadata-search` directory unless a step says to change into `infra/`.

## Prerequisites

- An AWS account in a Region where Amazon Bedrock Managed Knowledge Base is available. See [Supported AWS Regions](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-regions.html). The sample was tested in US East (N. Virginia) (`us-east-1`).
- For the web app, a Region where [AWS Lambda Web Functions](https://docs.aws.amazon.com/lambda/latest/dg/web-functions.html) are available. At launch these were `us-east-1`, `us-east-2`, `us-west-2`, `ap-northeast-1`, and `eu-west-1`. In another Region, deploy with `-c deployWebApp=false`.
- Node.js 22 or later and npm, for the AWS CDK app and to build the web app.
- [uv](https://docs.astral.sh/uv/), which installs Python and the AWS SDK for Python (Boto3) version 1.43.126 or later. Without uv, use Python 3.10 or later and `pip install "boto3>=1.43.126"`. Version 1.43.126 is the first Boto3 release with `metadataConfigurations`.
- An AWS CDK bootstrap that uses the default S3-managed encryption for its asset bucket. The web function's code can't be staged from a bootstrap bucket that is encrypted with a customer managed AWS KMS key.
- AWS credentials for an identity that can:
  - Deploy and delete AWS CDK stacks, which create the resources listed in [What gets deployed](#what-gets-deployed).
  - Run the scripts. They read the stack outputs (`cloudformation:DescribeStacks`), wait for or start ingestion jobs (`bedrock:ListIngestionJobs`, `bedrock:GetIngestionJob`, and `bedrock:StartIngestionJob`), read and update the knowledge base (`bedrock:GetKnowledgeBase`, `bedrock:UpdateKnowledgeBase`, and `iam:PassRole` on the knowledge base role, because `UpdateKnowledgeBase` takes the role again), and search it (`bedrock:Retrieve`).
  - Ask through agentic retrieval. `04_ask.py` also needs `bedrock:AgenticRetrieveStream`, `bedrock:GetDocumentContent`, and `bedrock:InvokeModelWithResponseStream`, as described in the [permissions for agentic retrieval](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-agentic-retrieve.html).

## Cost

The stack has no always-on compute. These charges apply:

- Standing cost, until you delete the stack: knowledge base storage for the 50 reports (about 46 KB with their metadata files), S3 storage, and with the web app one Secrets Manager secret.
- Ingestion, each time the data source syncs. The deploy syncs once, and again when the reports change.
- Per request: `Retrieve` (one run of the question set sends 30 requests) and agentic retrieval, including the managed models that plan, rerank, and answer.
- Web app: Lambda Web Function requests and compute, CloudFront requests and data transfer, and Amazon Cognito monthly active users. A web function scales to zero when it's idle.
- AWS Lambda and Amazon CloudWatch Logs, for the functions that run during `cdk deploy` and `cdk destroy`.

For details, see [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/), [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/), [Amazon CloudFront pricing](https://aws.amazon.com/cloudfront/pricing/), and [Amazon Cognito pricing](https://aws.amazon.com/cognito/pricing/). [Clean up](#clean-up) when you finish.

## Deploy

```bash
export AWS_REGION=<region>
make install          # or: uv sync, and npm ci in infra/, backend/, and frontend/
cd infra
npx cdk bootstrap     # once per account and Region
npx cdk deploy
cd ..
```

To deploy only the knowledge base, without the web app, run `npx cdk deploy -c deployWebApp=false` instead. That takes about 2 minutes. With the web app, the deploy builds the React app and the web function on your computer and takes about 8 minutes, most of it for the CloudFront distribution. You can add or remove the web app later with another deploy. The knowledge base isn't replaced.

The scripts and the CDK app use the default AWS credential chain, so you can also set `AWS_PROFILE`.

The stack creates IAM roles and policies, so `cdk deploy` lists those IAM changes and asks `Do you wish to deploy these changes? (y/n)`. Review the changes, then enter `y`.

`cdk deploy` uploads the reports and starts an ingestion job. The stack prints these outputs:

| Output                                               | Description                                                                            |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `KnowledgeBaseId`                                    | The knowledge base. The scripts read it for you.                                       |
| `DataSourceId`                                       | The data source of the reports                                                         |
| `BucketName`                                         | The bucket that holds the reports                                                      |
| `WebAppUrl`                                          | With the web app: the address to open in a browser                                     |
| `DemoUserPasswordSecretArn`                          | With the web app: the secret that holds the password of the demo users                 |
| `UserPoolId`, `UserPoolClientId`, `CognitoDomainUrl` | With the web app: the user pool, its app client, and the managed login domain          |
| `ApiEndpointDomainName`                              | With the web app: the endpoint of the web function. Only the distribution can call it. |

## Step 1: Sync the reports and their metadata

```bash
uv run scripts/01_sync.py
```

The first sync starts during `cdk deploy` and continues after the deploy finishes. The script waits until the latest ingestion job is `COMPLETE` and prints its statistics. In a test run, the sync of the 50 reports took about 2 minutes:

```text
Ingestion job <job-id>
  ingestion job: IN_PROGRESS (0 s)
  ...
  ingestion job: COMPLETE (122 s)
Scanned 50 documents and 50 metadata files, indexed 50, failed 0
```

A job can be `COMPLETE` with documents that weren't ingested. For example, a document with more than 10 values in a `STRING_LIST` attribute is left out, and only `failureReasons` of the job says so. The script prints `failureReasons` and stops with an error if a document failed. To start a new sync, for example after you change a file in the bucket, pass `--start`.

## Step 2: Measure the baseline

Before you change anything, record how the questions perform:

```bash
uv run scripts/02_measure.py --save baseline
```

The script sends each of the 30 questions to `Retrieve` with `numberOfResults` set to 5, counts the relevant reports in the results, and saves the run as `runs/baseline.json`. The following output is from a test run. Your numbers can differ by a few results.

```text
Searchable fields: none
Sending 30 questions

Relevant results in the top five, by group of questions
Questions                                   Relevant
------------------------------------------  --------
Author (3)                                  0/15
Product model (3)                           3/15
Project (3)                                 0/15
Status (3)                                  7/15
Combination of attributes (3)               1/6
All questions that name an attribute (15)   11/66
Control questions about report content (5)  5/5
```

The questions about the content of a report find it. The questions that name an attribute mostly don't, because the attribute isn't in the text. To see the reports that each question returned, add `--details`. For "reports written by Mary Major", the first result is `report-37`, whose text mentions her, and none of her five reports is in the top five.

## Step 3: Make metadata fields searchable

```bash
uv run scripts/03_make_searchable.py
```

The script makes `author`, `product_model`, `projects`, and `status` searchable. `UpdateKnowledgeBase` requires the name, the role, and the configuration of the knowledge base, so the script copies them from `GetKnowledgeBase` and adds `metadataConfigurations`. Then it waits until the status leaves `UPDATING`:

```text
  knowledge base: UPDATING (0 s)
  knowledge base: ACTIVE (4 s)

Metadata fields:
  author          STRING       ENABLED
  product_model   STRING       ENABLED
  projects        STRING_LIST  ENABLED
  status          STRING       ENABLED
```

The reports aren't synced again. Keep these points in mind when you set fields yourself:

- The list that you send replaces the current list. The script reads the current fields first and sends them back with the new ones. An empty list removes every field, which is what `--reset` sends.
- You can't change the type of an existing field. `projects` is a `STRING_LIST`, and the others are `STRING`.
- `department` and `doc_id` aren't in the list. The sample uses `department` only in filters, and `doc_id` is an internal ID. A metadata filter works on an attribute whether or not it's in the list.
- If an update can't be applied, the status becomes `UPDATE_UNSUCCESSFUL`, `failureReasons` says why, and the fields keep their previous values.

## Step 4: Measure again

```bash
uv run scripts/02_measure.py --until-stable --compare baseline
```

Results can take a moment to settle after the status returns to `ACTIVE`. With `--until-stable`, the script repeats the run every 60 seconds until two runs in a row return the same reports. In the test run, the first run after the update differed from the second in two questions, and the second and third agreed.

```text
Relevant results in the top five, by group of questions
Questions                                   Before  After
------------------------------------------  ------  -----
Author (3)                                  0/15    14/15
Product model (3)                           3/15    14/15
Project (3)                                 0/15    15/15
Status (3)                                  7/15    15/15
Combination of attributes (3)               1/6     6/6
All questions that name an attribute (15)   11/66   64/66
Control questions about report content (5)  5/5     5/5
```

The requests are the same as in Step 2. The setting is on the knowledge base. Two details are worth a look with `--details`:

- For "reports written by Mary Major", four of her five reports are now in the top five, in positions two to five. `report-37` still ranks first, because its text names her. Searchable fields add matches to the ranking. They don't remove the matches in the text.
- The control questions return the same report first as before.

## Step 5: Ask through agentic retrieval

Searchable fields also apply to [agentic retrieval](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-agentic-retrieve.html), where an agent plans searches and writes an answer:

```bash
uv run scripts/04_ask.py
```

The script asks "Which reports did Mary Major write, and what did each one cover?" with `AgenticRetrieveStream` and prints each trace step, the reports that each search returned, the answer, and the reports the answer cites. The following output is from a test run after Step 3, and the answer is shortened here.

```text
Searchable fields: author, product_model, projects, status
Question: Which reports did Mary Major write, and what did each one cover?

[   1.9 s] SpeculativeRetrieval IN_PROGRESS
[   2.9 s] SpeculativeRetrieval SUCCEEDED
           returned: report-37 report-05 report-04 report-03 report-01 report-02 report-36 report-38 report-39 report-40
[  12.3 s] Planning IN_PROGRESS

Answer:
Mary Major authored five monthly service reports, all within the Field Service department ...
[  12.3 s] Planning SUCCEEDED

Searches: 1
Cited reports: report-01, report-02, report-03, report-04, report-05, report-37
```

The first search returned all five of her reports, and the agent answered from them, with the status, product model, and projects of each. The agent reads the metadata that comes back with each result. When we ran the same question before Step 3, the search returned none of her reports, and the agent answered that it couldn't find any report that she wrote. To compare for yourself, run `uv run scripts/03_make_searchable.py --reset`, ask again, and then repeat Step 3.

To ask your own question, put it in quotes: `uv run scripts/04_ask.py "Which reports cover the Osprey project?"`.

## Step 6: Plan for different ways of asking

Users don't always type a value the way you stored it. The last ten questions of the question set ask in other ways, and `02_measure.py` prints them in a second table:

```text
Relevant results in the top five, for different ways of asking
Question                                   What changed                             Before  After
-----------------------------------------  ---------------------------------------  ------  -----
reports written by mary major              Lowercase                                0/5     4/5
reports written by Major                   Surname only                             0/5     4/5
reports written by Major, Mary             Reversed order                           0/5     4/5
reports written by M. Major                Initial                                  0/5     4/5
service report for the XR350               No hyphen                                0/5     4/5
service report for the XR 350              Space instead of hyphen                  0/5     4/5
reports that have been signed off          Paraphrase of approved                   1/5     4/5
Plant 2 expansion update                   Formal project name, stored in the list  1/5     5/5
Line 4 retrofit update                     Formal project name, not stored          0/5     0/5
reports from the Field Service department  Field isn't searchable                   2/5     2/5
```

To run only these questions, pass `--group variant`. What the table shows:

- Differences in case and word order, a surname alone, an initial, and a missing hyphen all matched.
- A name that isn't stored didn't match. The Sparrow project's reports don't store "Line 4 retrofit", so that question finds nothing. The Quartz project's reports store "Plant 2 expansion" in the same `STRING_LIST` as "Quartz", so both names work. Store values in the forms that users type, up to 10 values for each document.
- A paraphrase can match, but don't rely on it. Store the word that users type.
- `department` isn't searchable, so its question didn't change.

## Step 7: Add a filter for a hard constraint

A searchable field ranks. A metadata filter returns only the documents that match. Use both when a condition must always hold:

```bash
uv run scripts/05_filter.py
```

The script sends "service report for the XR-350" with a filter on the Quality department:

```text
Searchable fields: author, product_model, projects, status
Question: service report for the XR-350
Filter: {"equals": {"key": "department", "value": "Quality"}}

 1. report-39   0.68  Martha Rivera   XR-200   archived  Quality        Plant 2 expansion, Quartz
 2. report-15   0.48  Akua Mansa      XR-350   archived  Quality        Maple
 3. report-40   0.43  Martha Rivera   XR-350   approved  Quality        Juniper
 4. report-27   0.43  Paulo Santos    XR-350   archived  Quality        Harbor
 5. report-14   0.21  Akua Mansa      XR-200   draft     Quality        Cobalt

3 of the 3 relevant reports of the Quality department are in the results: report-15, report-27, report-40
```

Every result comes from the Quality department. Inside that set, the searchable `product_model` field ranks the XR-350 reports. Before Step 3, the same request returned one of the three. The first result is the Quality report whose text mentions the XR-350.

In an application, build the filter on your server from the attributes of the signed-in user, not from the question. The web app does this for the member of the Quality department.

## Web app

The web app runs the same steps from a browser. Open the `WebAppUrl` output and sign in as one of the demo users:

| User                  | Can do                                                                      |
| --------------------- | --------------------------------------------------------------------------- |
| `admin@example.com`   | Search every report, change the searchable fields, and run the question set |
| `quality@example.com` | Search and ask, limited to the reports of the Quality department            |

Both users have the same generated password. To read it:

```bash
aws secretsmanager get-secret-value --query SecretString --output text \
  --secret-id <DemoUserPasswordSecretArn>
```

![The Search view of the web app, with the results for a question of the question set and the relevant reports marked](docs/images/web-app.png)

The app has four views:

- Search sends a question to `Retrieve` and shows the top five reports with their metadata. For a question of the question set, it marks the relevant reports. Pin a result, change the searchable fields, and search again to see both.
- Searchable fields shows the six attributes of the reports and lets an administrator turn each one on or off. Turning a field off keeps it in the list as `DISABLED`, so its type is kept.
- Evaluate runs the question set and shows the two tables of `02_measure.py`. Runs are saved in the browser, so you can compare a run before a change with a run after it.
- Ask sends a question to `AgenticRetrieveStream` and shows the agent's steps, the answer as it streams, and the reports it cites.

### How a request is authorized

The API is one HTTP server that runs as an AWS Lambda Web Function. Two separate checks protect it:

1. The request must come through the distribution. The endpoint uses IAM authorization (`IamAuth`), and the web function's resource-based policy allows only this CloudFront distribution to call it. CloudFront signs each request with origin access control. A request sent to the endpoint's own domain name gets `403` from Lambda and never reaches the server.
2. The request must carry a user's ID token. Lambda knows nothing about the users of the web app, so the server verifies the Amazon Cognito ID token in the `Authorization` header itself: the signature, the issuer, the audience, the expiry, and that it's an ID token. Origin access control for a web function leaves the viewer's `Authorization` header in place and puts CloudFront's signature in a separate header, so the token reaches the server unchanged.

After that, the server reads two things from the verified token. Members of the `admins` group can search across departments and change the searchable fields. For other users, the server adds a metadata filter on their `custom:department` to every search and every question. If the attribute is missing or empty, the server returns `403` before calling Amazon Bedrock. The filter never comes from the request body or from the question.

One execution environment of a web function serves many requests at the same time. The server keeps each user's identity in the context of that request and never in a module-level variable, where another request could read it.

The server writes one log line for each request, with the method, the path, the status, and the time, and without the token, the user, or the text of the query. A web function writes its logs to a log group whose name ends in `.local`, and Lambda copies them to the log group without the suffix. The stack creates both, so that `cdk destroy` removes them.

### Run the web app on your computer

Deploy with `-c allowLocalhostCallback=true`, so that Amazon Cognito accepts `http://localhost:5173` as a callback URL. Then start the server and the app in two terminals:

```bash
cd backend
npm ci
KNOWLEDGE_BASE_ID=<KnowledgeBaseId> DATA_SOURCE_ID=<DataSourceId> \
  USER_POOL_ID=<UserPoolId> USER_POOL_CLIENT_ID=<UserPoolClientId> npm run dev
```

```bash
cd frontend
npm ci
# Copy the config.json that the deployed app serves at <WebAppUrl>/config.json
# to public/config.json, then:
npm run dev
```

The server listens on `localhost:3000` and calls Amazon Bedrock with your AWS credentials. The Vite dev server sends `/api` to it.

## Use your own documents

1. Put each document in `data/reports/` with a `<file name>.metadata.json` file next to it, and remove the sample reports. Or change the lists in `data/build_dataset.py`.
2. Replace `data/questions.json` with questions about your documents. Each question names the documents that are relevant to it by file name without the extension.
3. Change `SEARCHABLE_FIELDS` in `scripts/common.py`, and for the web app `FIELDS` in `backend/src/knowledge-base.ts`, to the fields of your documents.
4. Deploy again, and run the steps from Step 1.

These practices help when you choose fields:

- Make a field searchable when users name its values in their questions, such as people, product models, projects, and statuses. Leave out fields that you use only in filters and fields that hold internal IDs.
- Choose each type with care, because you can't change it later.
- Measure with the same questions before and after each change, and include questions about document content to confirm that they return the same results.

## Configuration

Pass these context values to `cdk deploy` with `-c key=value`, or edit `infra/cdk.json`.

| Key                      | Default | Description                                                                                                |
| ------------------------ | ------- | ---------------------------------------------------------------------------------------------------------- |
| `deployWebApp`           | `true`  | Deploys the web app. With `false`, the stack holds only the knowledge base and what the scripts need.      |
| `allowLocalhostCallback` | `false` | Adds `http://localhost:5173` to the callback URLs of the app client, for local development of the web app. |

Every script takes `--stack-name` (default `custom-metadata-search`) and `--region` to find the stack, and `--kb-id` to use another knowledge base. `01_sync.py` needs the stack, because it also reads the data source ID.

## Troubleshooting

| Symptom                                                               | What to check                                                                                                                                                                                                      |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `Stack custom-metadata-search isn't deployed`                         | Deploy first, or pass the `--region` or `--stack-name` you deployed with.                                                                                                                                          |
| `Unknown parameter in input: "metadataConfigurations"`                | Update Boto3 to 1.43.126 or later with `uv sync`, or `pip install "boto3>=1.43.126"`.                                                                                                                              |
| The numbers right after an update are lower than expected             | Results can take a moment to settle. Run `02_measure.py` with `--until-stable`.                                                                                                                                    |
| The knowledge base is `UPDATE_UNSUCCESSFUL`                           | Read `failureReasons`, which `03_make_searchable.py` prints. A common cause is a field that was removed and added again with another type.                                                                         |
| `Some documents weren't ingested`                                     | Read the `failure:` lines of `01_sync.py`. Check that no `STRING_LIST` attribute has more than 10 values.                                                                                                          |
| `AccessDeniedException` from `AgenticRetrieveStream`                  | Add the [permissions for agentic retrieval](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-agentic-retrieve.html) to the identity that runs `04_ask.py`.                                             |
| `AccessDeniedException` for `iam:PassRole` from `UpdateKnowledgeBase` | Allow the identity that runs `03_make_searchable.py` to pass the knowledge base role to `bedrock.amazonaws.com`.                                                                                                   |
| An API request of the web app fails with `500`                        | Read the log group of the web function, which is the `BackendLogs` log group of the stack. The server writes one line for each request and the details of each error. Log events can take a few minutes to arrive. |
| `cdk deploy` fails on a `AWS::Lambda::WebFunction` resource           | Check that Lambda Web Functions are available in your Region, or deploy with `-c deployWebApp=false`.                                                                                                              |
| `cdk deploy` reports that the environment isn't bootstrapped          | Run `npx cdk bootstrap` in `infra/` once for the account and Region.                                                                                                                                               |

## Development

```bash
make lint    # ruff, mypy --strict, tsc, oxlint
make test    # pytest (offline), jest (including cdk-nag), vitest
make synth   # cdk synth through cdk.json, without deploying
```

`cdk synth` fails on any cdk-nag AwsSolutions finding that is not acknowledged. The acknowledgements in `infra/lib/nag-suppressions.ts` list what to harden before production use, such as AWS WAF for the distribution and multi-factor authentication for the user pool.

The scoring rule exists in Python (`scripts/common.py`) and in TypeScript (`frontend/src/evaluation/scoring.ts`). Both are tested against the same cases in `tests/fixtures/scoring.json`.

## Clean up

To avoid ongoing charges, delete the stack:

```bash
cd infra
npx cdk destroy
```

The stack deletes the data source and its indexed content, the knowledge base with its searchable field settings, the buckets and every object in them, the IAM roles, the web app, and the log groups. Deleting the data source and the knowledge base can take more than 10 minutes.

Use `cdk destroy` rather than the console to delete the resources. That keeps the stack and its resources in step, so later deploys and deletes work as expected.

## Security

This sample is for demonstration. Review the cdk-nag acknowledgements and your organization's requirements before you adapt it.

Searchable metadata fields change ranking. They don't control access. The data source has document-level access control turned off (`aclEnabled: false`), so any identity that can call `Retrieve` or `AgenticRetrieveStream` on the knowledge base can read every report. The department filter of the web app is a metadata filter that the server adds, not a permission of the knowledge base. For permissions on individual documents, see the other patterns in this repository, which use document-level access control lists (ACLs).

Read [SECURITY.md](SECURITY.md) before you change how the web app authenticates or authorizes requests. It lists the security properties the sample depends on, and how to report a vulnerability.

## Contributing

See [CONTRIBUTING.md](../CONTRIBUTING.md).

## License

MIT-0. See [LICENSE](../LICENSE).
