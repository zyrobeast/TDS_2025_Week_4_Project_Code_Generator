from fastapi import FastAPI, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import uvicorn
import requests
import os
import subprocess
from dataclasses import dataclass
from typing import List, Annotated, Dict
from pydantic import BaseModel, HttpUrl, field_validator, StringConstraints
from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.usage import UsageLimits

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GITHUB_USER = os.getenv("GITHUB_USER")
GITHUB_KEY = os.getenv("GITHUB_KEY")
SECRET = os.getenv("SECRET")
AI_PIPE_TOKEN = os.getenv("AI_PIPE_TOKEN")


class Attachment(BaseModel):
    name: str
    url: Annotated[str, StringConstraints(pattern=r"^data:")]


class TaskRequest(BaseModel):
    email: str
    secret: str
    task: str
    round: int
    nonce: str
    brief: str
    checks: List[str]
    evaluation_url: HttpUrl
    attachments: List[Attachment]

    @field_validator("secret")
    def validate_secret(cls, v):
        if v != SECRET:
            raise ValueError("Secret key is incorrect")

        return v


@dataclass
class AgentDeps:
    task: TaskRequest


model = OpenAIResponsesModel("gpt-4o-mini",
                             provider=OpenAIProvider(base_url="https://aipipe.org/openai/v1/", api_key=AI_PIPE_TOKEN))

agent = Agent(model, retries=3, deps_type=AgentDeps)


@agent.system_prompt
async def add_task(ctx: RunContext[AgentDeps]) -> str:
    return f"""
              You are a professional developer.
              You have to edit files in src and tests directory to complete the given task.
              You have to do the following steps iteratively.
              1. Retrieve all the relevant existing files needed to complete the given task.
              2. Edit the required files.
                 -- In the src directory, create all the source code with good file structure.
                 -- In the tests directory, create all the necessary tests. The tests of same type must belong to the same file.
              4. Create or update the following scripts in the current directory.
                 -- build.sh - Which installs the necessary packages temporarily using tools like uvx and npx, executes all the tests. If the frontend needs to be compiled then do it in "{ctx.deps.task.task}/build" folder.
              5. Run the project using the given tool.
              6. Repeat the whole process if there is any error in the output of the build.sh
              
              After completing the task, update the readme file using update_readme function, then push the code into github using the git_push function.
              """


@agent.system_prompt
async def add_task(ctx: RunContext[AgentDeps]) -> str:
    readme_path = os.path.join(os.getcwd(), ctx.deps.task.task, "README.md")
    if os.path.exists(readme_path) and os.path.isfile(readme_path):
        readme_content = open(readme_path, 'r').read().strip()
    else:
        readme_content = ""

    return f"{f'Readme.md\n{readme_content}\n' if readme_content else ''}Given task :-\n{ctx.deps.task.brief}"


@agent.tool
def retrieve_files(ctx: RunContext[AgentDeps], files: List[str]) -> str:
    """Retrieve the contents of the given files."""
    print('Retrieve Files ' + str(files))
    combined_content = ""
    for file in files:
        file_path = os.path.join(os.getcwd(), f"{ctx.deps.task.task}", file)
        if not os.path.exists(file_path):
            raise ModelRetry(f"File \"{file}\" does not exist. Make sure the name matches one of the listed files.")
        if not os.path.isfile(file_path):
            raise ModelRetry(f"File \"{file}\" is not a file.")

        combined_content += "=====================================\n{file_path}\n=====================================\n"
        with open(file_path, "r") as reader:
            combined_content += reader.read() + "\n\n"

    return combined_content


@agent.tool
def edit_files(ctx: RunContext[AgentDeps], files: Dict[str, str]):
    """Edit files with the given text. Creates the file if not present. The key in the dictionary should be a file path, and the value should be the content of the file."""
    print('Edit files' + str(files.keys()))
    invalid_chars = {"/", "\\", ":", "*", "?", '"', "<", ">", "|"}
    reserved_names = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "LPT1", "LPT2", "LPT3"}

    for file in files.keys():
        file = os.path.basename(file)
        if any(char in file for char in invalid_chars):
            raise ModelRetry(f"{file} contains invalid characters.")

        if len(file) > 255:
            raise ModelRetry(f"File name \"{file}\" is too long. Max length is 255 characters.")

        base_name = os.path.splitext(file)[0].upper()
        if base_name in reserved_names:
            raise ModelRetry(f"File name \"{file}\" corresponds to a reserved keyword.")

    for file, content in files.items():
        file_path = os.path.join(os.getcwd(), f"{ctx.deps.task.task}", file)
        directory = os.path.dirname(file_path)
        if not os.path.exists(directory):
            os.makedirs(directory)

        with open(file_path, "w") as writer:
            writer.write(content)


def list_files_recursive(folder_path, remove_prefix):
    all_files = []
    if not os.path.exists(folder_path):
        return all_files

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            all_files.append(os.path.join(root, file).removeprefix(remove_prefix))

    return all_files


@agent.tool
def list_files(ctx: RunContext[AgentDeps]) -> List[str]:
    """List all the files in the current working directory."""
    print('List files')
    files = list_files_recursive(os.path.join(os.getcwd(), f"{ctx.deps.task.task}/src"),
                                 os.path.join(os.getcwd(), f"{ctx.deps.task.task}")) + list_files_recursive(
        os.path.join(os.getcwd(), f"{ctx.deps.task.task}/tests"), os.path.join(os.getcwd(), f"{ctx.deps.task.task}"))
    return files


@agent.tool
def run_project(ctx: RunContext[AgentDeps]) -> str:
    """Builds the project and returns the output"""
    print('Run Project')
    try:
        file_path = os.path.join(os.getcwd(), f"{ctx.deps.task.task}", "build.sh")
        os.chmod(file_path, 0o755)

        result = subprocess.run(file_path, shell=True, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        print(result.stdout)
        return result.stdout
    except subprocess.CalledProcessError as e:
        print(e.stderr)
        return f"Error: {e.stderr}"
    except PermissionError:
        return "Permission denied: Unable to change file permissions."
    except Exception as e:
        print(f"Unexpected error: {str(e)}")
        return f"Unexpected error: {str(e)}"


@agent.tool
def update_readme(ctx: RunContext[AgentDeps], readme_content: str):
    """Updates the readme file. The readme file should contain summary, setup, usage, code explanation, license"""
    print('Update Readme')
    with open(os.path.join(os.getcwd(), f"{ctx.deps.task.task}", "README.md"), "w") as writer:
        writer.write(readme_content)


@agent.tool
def git_push(ctx: RunContext[AgentDeps], commit_message: str):
    """Requires the commit message and pushes the project to GitHub."""
    print('Git Push')
    try:
        result = subprocess.run(
            [os.path.join(os.getcwd(), "git_push.sh"), ctx.deps.task.task, commit_message],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )

        if ctx.deps.task.round == 1:
            headers = {
                "Authorization": f"token {GITHUB_KEY}",
                "Content-Type": "application/json"
            }
            add_license_to_repo(ctx.deps.task.task, headers)
            enable_github_pages(ctx.deps.task.task, headers)
    except subprocess.CalledProcessError as e:
        print(f"Error executing the script: {e.stderr}")
    except Exception as e:
        print(f"An unexpected error occurred: {str(e)}")


def add_license_to_repo(repo_name, headers):
    file_url = f"https://api.github.com/repos/{GITHUB_USER}/{repo_name}/contents/LICENSE"

    mit_license = """
    MIT License

    Copyright (c) [year] [fullname]

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    provided to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
    """

    file_data = {
        "message": "Add MIT License",
        "content": mit_license.encode("utf-8").decode("utf-8"),  # Base64 encode the license content
        "branch": "main"  # Use the default branch (main)
    }

    response = requests.put(file_url, json=file_data, headers=headers)
    if response.status_code == 201:
        print("MIT License added successfully.")
    else:
        print(f"Failed to add MIT License. Status code: {response.status_code}")
        print(response.json())


def enable_github_pages(repo_name, headers):
    pages_url = f"https://api.github.com/repos/{GITHUB_USER}/{repo_name}/pages"

    pages_data = {
        "source": {
            "branch": "main",
            "path": "/"
        }
    }

    response = requests.post(pages_url, json=pages_data, headers=headers)

    if response.status_code == 201:
        print(f"GitHub Pages enabled for {repo_name}.")
    else:
        print(f"Failed to enable GitHub Pages. Status code: {response.status_code}")
        print(response.json())


def create_github_repository(task_folder):
    github_api_url = f"https://api.github.com/user/repos"

    repo_name = task_folder
    repo_description = f"Repository for task: {task_folder}"

    data = {
        "name": repo_name,
        "description": repo_description,
        "private": False
    }

    headers = {
        "Authorization": f"token {GITHUB_KEY}",
        "Content-Type": "application/json"
    }

    response = requests.post(github_api_url, json=data, headers=headers)

    if response.status_code == 201:
        print(f"GitHub repository \"{repo_name}\" created successfully!")
    else:
        print(f"Failed to create GitHub repository. Status code: {response.status_code}")
        print(response.json())


def generate_code(task: TaskRequest):
    if task.round == 1:
        create_github_repository(task.task)

    try:
        subprocess.run(["git", "clone", f"https://github.com/{GITHUB_USER}/{task.task}.git"], check=True)
    except Exception as _:
        print("Failed to clone repository.")
        return

    main_folder = os.path.join(os.getcwd(), task.task)
    src_folder = os.path.join(main_folder, "src")
    if not os.path.exists(src_folder):
        os.makedirs(src_folder)

    test_folder = os.path.join(main_folder, "tests")
    if not os.path.exists(test_folder):
        os.makedirs(test_folder)

    try:
        agent.run_sync(deps=AgentDeps(task=task), usage_limits=UsageLimits(tool_calls_limit=100))
    except Exception as e:
        print(e)
        print("Failed while generating code.")

    print('Completed generation')
    if os.path.exists(task.task):
        try:
            subprocess.run(['rm', '-rf', task.task], check=True)
            print(f"Successfully removed: {task.task}")
        except subprocess.CalledProcessError as e:
            print(f"Error: {e}")

@app.get("/")
async def root():
    return {
        "author": "zyrobeast",
        "endpoints": [
            {
                "endpoint": "/",
                "methods": ["POST"],
                "description": "This endpoint allows you to submit a task for processing (such as solving a captcha). You need to provide the necessary details and attachments, and the system will process your request and return the result.",
                "body_format": {
                    "email": {
                        "type": "string",
                        "description": "Your email address. This helps identify your request and allows us to send you notifications or updates related to the task."
                    },
                    "secret": {
                        "type": "string",
                        "description": "A secret key or token provided to you for authentication. This ensures the request is legitimate and is tied to your user account.",
                    },
                    "task": {
                        "type": "string",
                        "description": "A unique identifier for the task you're submitting. This helps the system track the specific task you're working on (e.g., 'captcha-solver-xyz').",
                    },
                    "round": {
                        "type": "integer",
                        "description": "The round number for the task. Tasks may have multiple rounds, and this integer specifies which round you're working on."
                    },
                    "nonce": {
                        "type": "string",
                        "description": "A nonce (a random string) that should be included in the response to verify the authenticity of the request. It's used for security and tracking purposes."
                    },
                    "brief": {
                        "type": "string",
                        "description": "A short description of the task you're submitting. This helps provide context to the system (e.g., 'Solve the captcha challenge')."
                    },
                    "checks": {
                        "type": "array of strings",
                        "description": "A list of criteria or checks the task will be evaluated against. For example, 'Check if the solution is correct', 'Ensure the image meets quality standards', etc."
                    },
                    "evaluation_url": {
                        "type": "string",
                        "description": "A URL where the results or evaluation of your task will be sent once it's processed. This is where you'll receive confirmation or any relevant feedback."
                    },
                    "attachments": {
                        "type": "array of objects",
                        "description": "A list of files or attachments related to the task. Typically, this will include images (e.g., a captcha image) that need to be processed.",
                        "items": {
                            "name": {
                                "type": "string",
                                "description": "The name of the attachment file (e.g., 'captcha_image.png'). This helps identify the file you're submitting."
                            },
                            "url": {
                                "type": "string",
                                "description": "The base64-encoded data of the file you're attaching (e.g., the captcha image). This allows the system to process the file directly without needing an external URL."
                            }
                        }
                    }
                }
            }
        ]
    }


@app.post("/")
async def root(task: TaskRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(generate_code, task)

    return JSONResponse(status_code=200, content={"status": "queued"})


if __name__ == "__main__":
    uvicorn.run(app)