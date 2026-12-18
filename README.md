# CSC325-Group5-Capstone
Capstone project for CSC325

## Team Members
- Kevin Trejo Aleman
- Bryan Morel
- Desteny Blair
- Michael Fernandez
- Alexander Ciamillo


## Project Overview

FindIt is a campus Lost & Found application designed to help students, faculty,
and staff report missing or recovered items and search the campus-wide catalog
for possible matches. It addresses the difficulty of coordinating lost and found
reports across a large campus by providing a single, searchable place to publish
item details, building locations, dates, colors, categories, and specific areas.

Signed-in users can submit both lost and found reports, manage the reports they
own, and browse or search the catalog. Found-item reports can include images,
ownership-verification questions, and private information requests for the
reporter.

The project also incorporates AI-assisted functionality. Lost reports can be
checked against found-item listings for possible matches, and uploaded photos
can be analyzed to suggest visible item names, categories, colors, and descriptions.
The overall goal of the project is to make campus Lost & Found processes easier
to use, more consistent, and more effective through clear reporting and practical
AI-supported assistance.

## Project Requirements

### Functional Requirements

- Users can register, log in, log out, view account information, and update their username.
- Signed-in users can report lost or found items with item details, color, category,
  campus building, and date; a specific area is optional.
- Found-item reports require a time and may include an optional ownership-verification question.
- Users can view, edit, and delete reports they own through the dashboard.
- Visitors and users can browse, search, filter, sort, and view report details.
- Signed-in users can send private information requests on another user's report.
- Report owners can view received information requests in their dashboard.
- Signed-in users can upload found-item images; approved images are public.
- Administrators can approve uploaded images and manage reports through Django admin.
- Lost reports can be checked against found reports for possible AI-powered matches.
- Signed-in users can analyze a supported photo to receive suggested item name,
  category, color, and description details without automatically saving a report.

### Non-Functional Requirements

- Protect account access with Django authentication and password validation.
- Use login requirements, authorization checks, and CSRF protection for protected actions.
- Keep private images and information requests restricted to authorized users.
- Provide clear forms, navigation, messages, catalog controls, and responsive layouts.
- Validate form data and uploaded images and return controlled responses for invalid input.
- Keep the application organized through Django models, views, forms, routes, and migrations.
- Handle AI failures with user-friendly messages without preventing report submission.
- Use MongoDB for application data and local or S3-compatible storage for uploaded images.

### User Roles and Permissions

| Role | Permissions |
|---|---|
| Unauthenticated Visitor | View the home page, catalog, public item details, and approved images; register or log in. Cannot submit reports or access the dashboard. |
| Authenticated User | Submit reports, view public reports, manage owned reports and account information, and send private information requests. Cannot edit or delete another user's reports. |
| Administrator or Authorized Staff | Use all authenticated-user capabilities and manage reports or approve uploaded images with the appropriate Django permissions. |

## System Specifications

| Component | Technology | Purpose |
|---|---|---|
| Programming languages | Python 3.13 in CI; HTML, CSS, JavaScript | Application logic and browser interface. |
| Frontend | Django-generated pages, HTML, CSS, JavaScript | Browser UI and interactions. |
| Backend and authentication | Django 6.1.2; Django authentication | Web framework, accounts, routing, and permissions. |
| Database | MongoDB; `django-mongodb-backend` 6.1.0 | Django integration for persistent application data. |
| AI service and model | Google Gemini API; `gemini-3.5-flash-lite` | Item matching and photo analysis. |
| Image processing and storage | Pillow 13.0.0; local filesystem or `django-storages` 1.14.6 with S3 | Validates images and stores uploads locally or in optional S3-compatible storage. |
| Web server | Gunicorn 27.0.1; Django development server | WSGI and local development serving. |
| Testing | Django test framework | Automated application tests. |
| CI/CD | GitHub Actions | Runs tests and AI evaluation; packages application files. |
| Version control | Git and GitHub | Source history and collaboration. |
| UI/UX prototyping | Figma | Interface prototype. |

### Runtime Environment and External Service Dependencies

The application requires Python, the dependencies in `requirements.txt`, MongoDB,
`DJANGO_SECRET_KEY`, and `MONGODB_URI`. Live AI matching and photo analysis require
the Gemini API and `GEMINI_API_KEY`. S3-compatible storage is optional; image
uploads use the local filesystem by default.

## Figma Prototype
https://www.figma.com/make/In6Vtbg64vXmH21s9Ew4pK/FindIt-Website?t=Y2URXDZFGEdrHsjn-1

The prototype provided a visual reference for FindIt's main user flow: visiting
the home page, browsing the catalog, viewing item details, and switching between
lost and found reports in the reporting form.

## System Architecture

```mermaid
floflowchart LR
    Browser["Browser\nHTML, CSS, JavaScript"]
    Routes["Django URL Routing"]
    Views["Views and Forms"]
    Auth["Django Authentication\nand Permissions"]
    Logic["Application Business Logic"]
    MongoDB["MongoDB"]
    Gemini["Google Gemini API"]
    Storage["Image Storage\nLocal Filesystem or S3"]

    Browser -->|"HTTP requests"| Routes
    Routes --> Views
    Views --> Auth
    Views --> Logic
    Logic -->|"Matching or photo analysis"| Gemini
    Gemini -->|"Structured AI response"| Logic
    Logic -->|"Save or retrieve reports"| MongoDB
    Views -->|"Upload or permission-checked image access"| Storage
    Storage -->|"Approved image or authorized unapproved image"| Views
    Views -->|"Rendered HTML, redirects, or JSON"| Browser
```

The browser sends requests to Django, which applies authentication and business
logic, reads and writes application data in MongoDB, and calls Gemini for item
matching or photo analysis. Django serves uploaded images from local storage or
optional S3-compatible storage with permission-checked access, then returns
rendered pages or data to the browser.

## UML Diagrams

### Use Case Diagram

```mermaid
flowchart LR
    Visitor["Unauthenticated Visitor"]
    User["Authenticated User"]
    Admin["Administrator or Authorized Staff"]

    subgraph FindIt["FindIt Campus Lost & Found System"]
        Register(["Register an account"])
        Login(["Log in"])
        Logout(["Log out"])
        Browse(["Browse and search reports"])
        Details(["View item details"])
        Lost(["Report a lost item"])
        Found(["Report a found item"])
        ManageOwned(["Edit and delete owned reports"])
        Account(["Manage account information"])
        SendRequest(["Send private information requests"])
        ViewRequests(["View received information requests"])
        Match(["Find possible matches using AI"])
        Photo(["Analyze photos using AI"])
        ManageReports(["Manage reports with appropriate permissions"])
        ApproveImages(["Approve uploaded images"])
    end

    Visitor --> Register
    Visitor --> Login
    Visitor --> Browse
    Visitor --> Details

    User --> Logout
    User --> Browse
    User --> Details
    User --> Lost
    User --> Found
    User --> ManageOwned
    User --> Account
    User --> SendRequest
    User --> ViewRequests
    User --> Match
    User --> Photo

    Admin --> ManageReports
    Admin --> ApproveImages
```

This use case diagram shows the public actions available to visitors and the
authenticated actions available to signed-in users. Administrators or staff
with the required Django permissions can additionally manage reports and approve
uploaded images; they do not receive claim or returned-item workflows.

### Class Diagram

```mermaid
classDiagram
    class User {
        +id
        +username
        +email
        +password
        +is_staff
        +is_superuser
    }

    class FoundItem {
        +id
        +report_type
        +item_name
        +description
        +color
        +category
        +location
        +specific_area
        +ownership_question
        +date_found
        +time_found
        +image
        +image_approved
        +created_at
    }

    class FoundItemInquiry {
        +id
        +message
        +created_at
    }

    User "1" --> "0..*" FoundItem : reporter
    User "1" --> "0..*" FoundItemInquiry : requester
    FoundItem "1" --> "0..*" FoundItemInquiry : item
```

The diagram shows that each report belongs to one user, and each private
information request links one requester to one report. A user or report can
have multiple associated reports or requests.

### Sequence Diagram

```mermaid
sequenceDiagram
    actor User
    participant Browser as Frontend
    participant Django as Django Backend
    participant MongoDB
    participant Gemini as Gemini API

    User->>Browser: Enter lost-item details
    Browser->>Django: POST matching request
    Django->>Django: Check login and validate request
    Django->>MongoDB: Fetch saved found-item reports
    MongoDB-->>Django: Return candidate reports
    alt No candidate reports
        Django-->>Browser: Return empty matches
    else Candidates available
        Django->>Gemini: Compare lost details with candidates
        Gemini-->>Django: Return possible matches and explanations
        Django->>MongoDB: Fetch matching saved reports
        MongoDB-->>Django: Return matching reports
        Django-->>Browser: Return matches as JSON
    end
    Browser-->>User: Display possible matches
```

The sequence shows that matching is available to signed-in users. Django loads
saved found reports from MongoDB, asks Gemini to identify possible matches when
candidates exist, and returns validated results to the frontend.

## Database Design

The application uses MongoDB through `django-mongodb-backend` to persist Django
authentication data, item reports, and private information requests. Django
authentication hashes user passwords before they are stored.

| Model | Purpose | Relationships |
|---|---|---|
| `User` | Django account and authentication data. | A user can report many `FoundItem` records and send many `FoundItemInquiry` requests. |
| `FoundItem` | Stores both lost and found reports, distinguished by `report_type`. | Each report belongs to one reporting user and can have many information requests. |
| `FoundItemInquiry` | Stores a private message requesting information about a report. | Each request belongs to one requester and one `FoundItem`. |

## AI Integration

**AI-Powered Item Matching:** Signed-in users can check a lost-item description
against saved found reports. The backend sends the lost-item details and found
report candidates to Google Gemini, which returns possible matches and brief
explanations. If Gemini is unavailable or returns an unusable response, the app
shows a friendly message and users can still submit their report.

**AI-Powered Photo Analysis:** Signed-in users can upload a photo for Google
Gemini to suggest visible item names, categories, colors, and descriptions;
when multiple items are detected, users can select one to automatically populate
report fields. Analysis results are not saved as a report automatically.
Unsupported or invalid images, missing Gemini configuration, timeouts, and
other service failures produce user-friendly errors without exposing API details.

## Testing Results

The following Django test results are from GitHub Actions:

| Result | Value |
|---|---:|
| Tests executed | 94 |
| Passed | 94 |
| Failed | 0 |
| Execution time | 3.726 seconds |
| Django system check | No issues |

| AI evaluation metric | Result | Required |
|---|---:|---:|
| Golden-set accuracy | 100% | 80% |
| Hallucination check | 100% | 100% |
| Counterfactual consistency | 100% | 100% |

The AI evaluation uses deterministic matching with supplied candidates; it does
not make live Gemini API requests. Simulated Gemini errors and timeouts in the
Django tests are intentional cases for verifying error handling. Local Django
testing was blocked because MongoDB was unavailable, but all 94 tests passed in
GitHub Actions.

These results are verified in the successful [GitHub Actions run on
`kevin-ta-cs-patch-2` (December 3, 2026)](https://github.com/kevin-ta-cs/CSC325-Group5-Capstone/actions/runs/47169961568).

## CI/CD and Deployment

GitHub Actions runs on pushes and pull requests to `main`. Jobs use Ubuntu and
Python 3.13, install dependencies from `requirements.txt`, and run the Django
tests with a MongoDB 7 service. On pull requests, the workflow also runs the AI
evaluation suite after tests pass.

On pushes to `main`, the workflow copies the Django application and
`requirements.txt` into a deployment package and uploads it as a GitHub Actions
artifact. This packages the application but does not deploy it to a live hosting
service.

## Python-Generated Web Pages

The main application pages are generated from Python source in `pages.py`.
Django admin uses a custom HTML template at
`DjangoLostandFound/myapp/templates/admin/base_site.html`.

Signed-in members can toggle between lost-item and found-item reports. Each
report includes a required category, campus building, and date, with labels
reflecting whether the item was lost or found. Found-item reports also collect
a time. Both types support a specific-area detail. Buildings are selected from
the existing campus building list. Submitted reports are saved and displayed
in the campus catalog; the category choices match the catalog filters. The
home page shows up to six randomly selected reports, while Browse items opens
the searchable and filterable catalog in pages of 25 reports. Members can edit
or delete their own reports from the user dashboard.

The report form follows the prototype's in-place lost/found toggle. Found
reports may include an ownership-verification question, which users can respond
to through a private information request; item claiming itself is not
implemented. Selecting a catalog item opens its detail page with its category,
description, building, date, and (for found reports) time. Signed-in users can
send private information requests for saved reports; requests appear only in
the reporter's dashboard. Static sample listings are viewable but do not have a
reporter to receive requests.

Found-item reports may include an image. Uploaded images remain private to the
reporter and report administrators until a user with `change_founditem`
permission approves them from the dashboard or Django admin. Only approved
images appear in public listings and detail pages. By default, local
development stores files under `DjangoLostandFound/media/`, which is excluded
from Git. For shared or deployed use, configure an S3-compatible object-storage
bucket as described below so every application instance can access the same
uploads.

# Running the Project

## Prerequisites
- Python 3.13 or a version compatible with the project's dependencies
- Git
- Access to the team's MongoDB database

## Installation and Setup

1. Clone the repository and open it in VS Code.
2. Open a terminal in the project directory.
3. Install the required dependencies:

   ```bash
   python3 -m pip install -r requirements.txt
   ```

   On Windows, use `py` if the Python launcher is installed, or `python` otherwise. If neither command works, install Python and enable **Add python.exe to PATH** in the installer, then restart VS Code.

4. Copy `.env.example` to `.env` inside the outer `DjangoLostandFound` folder,
   alongside `manage.py`. Set your own authorized credentials in `.env`; never
   commit or share it.

   For uploads shared across machines or deployment instances, create a
   private S3 bucket in AWS. Keep **Block all public access** enabled and use
   **Bucket owner enforced** object ownership. Give the app an IAM role where
   possible; otherwise, create access keys for a dedicated IAM user whose
   policy is limited to this bucket. The app needs `s3:GetObject`,
   `s3:PutObject`, and `s3:DeleteObject` for the bucket's
   `found_item_images/*` objects.

   Set the bucket name and AWS region in `.env` for local testing, or in your
   hosting provider's runtime environment/secrets for deployment:

   ```dotenv
   AWS_STORAGE_BUCKET_NAME=your-private-bucket-name
   AWS_S3_REGION_NAME=your-bucket-region
   AWS_ACCESS_KEY_ID=your-dedicated-access-key
   AWS_SECRET_ACCESS_KEY=your-dedicated-secret-key
   ```

   Do not add credentials to source control. For AWS S3, leave
   `AWS_S3_ENDPOINT_URL` unset. The application serves images from the private
   bucket through its existing permission-checked route, so the bucket does
   not need public access or browser CORS rules. If
   `AWS_STORAGE_BUCKET_NAME` is unset, uploads remain local and are not shared.
   Existing local uploads are not copied automatically; migrate them to the
   bucket while preserving their `found_item_images/...` paths.

5. Navigate to the Django application directory:
## Running the Project

- **Prerequisites:** Python 3.13 (used by CI), Git, and access to MongoDB.
  Gemini credentials are needed only for AI features; S3 storage is optional.
- **Install dependencies** from the repository root:

  ```bash
  python3 -m pip install -r requirements.txt
  ```

- **Configure environment:** Create `.env` beside `manage.py` in
  `DjangoLostandFound/`. Set the required application values and, optionally,
  the Gemini API key:

  ```dotenv
  DJANGO_SECRET_KEY=replace-with-a-long-random-secret
  MONGODB_URI=your-mongodb-connection-uri
  GEMINI_API_KEY=your-gemini-api-key
  ```

  `DJANGO_SECRET_KEY` and `MONGODB_URI` are required. `GEMINI_API_KEY` is
  required only to use matching and photo analysis. Do not commit the `.env` file.

- **Optional S3-compatible storage:** Add the bucket settings below to `.env`.
  Without `AWS_STORAGE_BUCKET_NAME`, images use local filesystem storage.

  ```dotenv
  AWS_STORAGE_BUCKET_NAME=your-bucket-name
  AWS_S3_REGION_NAME=your-region
  AWS_ACCESS_KEY_ID=your-access-key-id
  AWS_SECRET_ACCESS_KEY=your-secret-access-key
  AWS_S3_ENDPOINT_URL=https://your-s3-compatible-endpoint
  ```

6. Start the development server:
  `AWS_S3_ENDPOINT_URL` is only needed for compatible providers; AWS role-based
  credentials may be used instead of access-key variables.

- **Apply database migrations** and start the development server:

  ```bash
  cd DjangoLostandFound
  python3 manage.py migrate
  python3 manage.py runserver
  ```

- **Run automated tests** from `DjangoLostandFound/` with MongoDB available:

  ```bash
  python3 manage.py test myapp --noinput
  ```

## Security

- Django authentication hashes passwords and applies password validation.
- CSRF middleware protects state-changing requests.
- Ownership checks restrict report edits and deletions; administrative actions
  require the appropriate Django permissions.
- Secret keys, database URIs, and API credentials are supplied through
  environment variables rather than source code.
- Photo-analysis uploads are validated for format, size, image integrity, and
  dimensions before being sent to Gemini.


## AI Usage

- **Google Gemini:** Used within the application for AI-powered item matching and photo analysis.
- **Development tools:** At least one team member used ChatGPT and GitHub Copilot
  to assist with code implementation, testing, and documentation.

AI-generated suggestions were reviewed and tested during development.


## Deployment Link
https://csc325-group5-capstone-1.onrender.com
