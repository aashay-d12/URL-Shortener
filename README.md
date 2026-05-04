# URL Shortener

A serverless URL shortener built for a cloud computing lab. It works like a small Bit.ly clone: users submit a long URL, the backend stores it in DynamoDB, and API Gateway exposes a short URL that redirects visitors to the original address.

## Stack

- **AWS Lambda**: Runs the backend logic without managing servers.
- **Amazon API Gateway HTTP API**: Exposes public HTTP endpoints.
- **Amazon DynamoDB**: Stores short-code to long-URL mappings and click analytics.
- **AWS SAM**: Defines and deploys the cloud infrastructure.
- **Python 3.12**: Lambda runtime.

## Features

- Create a short URL for any valid `http` or `https` URL.
- Optionally choose a custom short code.
- Redirect short links to their original long URLs.
- Track total clicks and latest access time.
- Return simple JSON errors for invalid URLs, duplicate codes, and missing links.
- Fully serverless and pay-per-request friendly.

## Architecture

```mermaid
flowchart LR
    User["Client / Browser"] --> Api["API Gateway HTTP API"]
    Api --> Lambda["URL Shortener Lambda"]
    Lambda --> Ddb["DynamoDB UrlTable"]
    Lambda --> Api
    Api --> User
```

## Project Structure

```text
.
├── template.yaml
├── src
│   ├── app.py
│   └── requirements.txt
├── events
│   ├── create-url.json
│   ├── redirect-url.json
│   └── stats-url.json
├── tests
│   └── test_app.py
└── README.md
```

## API Endpoints

### 1. Create Short URL

```http
POST /shorten
Content-Type: application/json
```

Request:

```json
{
  "longUrl": "https://aws.amazon.com/serverless/",
  "customCode": "aws-lab"
}
```

`customCode` is optional. If it is not provided, the Lambda generates a random 7-character code.

Response:

```json
{
  "code": "aws-lab",
  "longUrl": "https://aws.amazon.com/serverless/",
  "shortUrl": "https://your-api-id.execute-api.region.amazonaws.com/aws-lab",
  "createdAt": 1710000000
}
```

### 2. Redirect Short URL

```http
GET /{code}
```

Example:

```http
GET /aws-lab
```

If the code exists, API Gateway returns a `302` response with the original URL in the `Location` header. The browser follows this header and opens the long URL.

### 3. View Link Stats

```http
GET /stats/{code}
```

Response:

```json
{
  "code": "aws-lab",
  "longUrl": "https://aws.amazon.com/serverless/",
  "createdAt": 1710000000,
  "lastAccessedAt": 1710000300,
  "clicks": 4
}
```

## How It Works

1. A client sends `POST /shorten` with a long URL.
2. Lambda validates that the URL starts with `http` or `https`.
3. Lambda either accepts the provided `customCode` or generates a short code using SHA-256, randomness, and a base-62 alphabet.
4. Lambda writes an item to DynamoDB.
5. DynamoDB stores the short code as the partition key.
6. Lambda returns the generated short URL.
7. When a user opens `GET /{code}`, Lambda looks up the code in DynamoDB.
8. If found, Lambda increments the click counter and returns HTTP `302`.
9. The browser redirects to the original long URL.

## DynamoDB Table Design

Table name is created by CloudFormation/SAM.

| Attribute | Type | Purpose |
| --- | --- | --- |
| `code` | String | Partition key and short URL code |
| `longUrl` | String | Original destination URL |
| `createdAt` | Number | Unix timestamp when link was created |
| `clicks` | Number | Number of redirects |
| `lastAccessedAt` | Number | Unix timestamp of latest redirect |

The table uses `PAY_PER_REQUEST` billing, so there is no need to preconfigure read/write capacity for a lab project.

## Deploy

Install and configure these first:

- AWS CLI
- AWS SAM CLI
- An AWS account with permissions for Lambda, API Gateway, DynamoDB, IAM, and CloudFormation

Then run:

```bash
sam build
sam deploy --guided
```

During guided deployment:

- Choose a stack name such as `url-shortener-lab`.
- Choose your AWS region.
- Confirm IAM role creation.
- Save the generated config when SAM asks.

After deployment finishes, SAM prints the `ApiUrl` output. Use that base URL for requests.

## Test With curl

Replace `API_URL` with the deployed output.

Create a short URL:

```bash
curl -X POST "$API_URL/shorten" \
  -H "Content-Type: application/json" \
  -d "{\"longUrl\":\"https://aws.amazon.com/serverless/\",\"customCode\":\"aws-lab\"}"
```

Open the short link:

```bash
curl -i "$API_URL/aws-lab"
```

View stats:

```bash
curl "$API_URL/stats/aws-lab"
```

## Local Tests

The tests mock DynamoDB, so they do not need AWS credentials.

```bash
python -m unittest discover -s tests
```

## Important Files

- `template.yaml`: Defines API Gateway, Lambda, DynamoDB, IAM permissions, and stack outputs.
- `src/app.py`: Contains request routing, URL creation, redirect handling, DynamoDB access, and stats logic.
- `tests/test_app.py`: Verifies the main backend behavior without calling AWS.
- `events/*.json`: Example API Gateway events for local Lambda testing.

## Cleanup

To avoid AWS charges after the lab:

```bash
sam delete
```
