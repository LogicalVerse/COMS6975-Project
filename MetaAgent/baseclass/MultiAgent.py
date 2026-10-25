import os
import re
import copy
from openai import OpenAI
import json
import sys

from baseclass.LLM import LLM
from tools import TOOL_MAPPING

# Logs go to MetaAgent/workspace regardless of the caller's cwd (override with METAAGENT_WORKSPACE).
WORKSPACE_DIR = os.getenv("METAAGENT_WORKSPACE",
                          os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workspace"))

# Tolerates `<STATE_TRANS>:3`, `<STATE_TRANS>: **3**`, `<State_TRANS>: 3` (gpt-4o-mini) etc.
STATE_TRANS_RE = re.compile(r"<STATE_TRANS>\s*:?\s*[*`'\"]*\s*([\w-]+)", re.IGNORECASE)
EXECUTE_RE = re.compile(r"<execute>\s*```[ \t]*(?:python3?|py)?[ \t]*\n?(.*?)```", re.DOTALL)

CODE_TOOL_PROMPT = ("- code_interpreter: to run Python, put the code in your reply as\n"
                    "<execute>```python\n<your code>\n```</execute>\n"
                    "It runs after your reply and you receive its stdout or error. Use print() for anything you need to see "
                    "(this is not a notebook). Put all code in one block. Never put <STATE_TRANS> inside code.\n")


class MultiAgentSystem:
    def __init__(self, agents_json, states_json, max_turns_per_state=4):
        # Deep-copy so building several systems from one spec (e.g. replays) never shares or mutates prompts.
        agents_json = copy.deepcopy(agents_json)
        states_json = copy.deepcopy(states_json)
        self.agents = {agent['agent_id']: agent for agent in agents_json}
        self.states = {state['state_id']: state for state in states_json['states']}
        self.transitions = states_json['transitions']
        #print("Transitions:\n",self.transitions,"\n======")
        self.listeners = {state['state_id']: state.get('listener', []) for state in states_json['states']}
        self.agents_json = agents_json
        self.states_json = states_json
        self.max_turns_per_state = max_turns_per_state
        self.llms = {}
        self.initialize_agents()
        self.codeinterpreter = TOOL_MAPPING['execute_code']
        self.file_writer = '''
        When you want to write the result to a file, use the following format:
    <file_write>
    FILE_PATH: <the path to the file you want to write to>
    CONTENT:
    <the content you want to write to the file>
    <\\file_write>

    Here is an example:
    <file_write>
    FILE_PATH: game.py
    CONTENT:
    import pygame
    import sys

    # Initialize Pygame
    pygame.init()
    screen = pygame.display.set_mode((400, 300))
    pygame.display.set_caption('My Game')

    # Game loop
    <\\file_write>
    '''
        self.running_log = ""
        self.current_state_id = None  # 添加当前状态id

    def reset(self):
        self.llms = {}
        self.initialize_agents()

    def initialize_agents(self):
        for agent_id, agent in self.agents.items():
            system_prompt = self.build_system_prompt(agent)
            #print("=========check agent==========",agent_id,updated_agent,"\n==========")
            self.llms[agent_id] = LLM(system_prompt=system_prompt, use_azure=True)

    def build_system_prompt(self, agent):
        # Returns the full prompt without modifying the agent spec (upstream appended in place on every init).
        tools_description = ""
        if agent.get('tools'):
            tools_description = " You can use the following tools:\n"
            for tool in agent['tools']:
                if tool == "code_interpreter":
                    tools_description += CODE_TOOL_PROMPT
                if tool == "search_engine":
                    tools_description += '''- search_engine: Use it with <execute>```python 
                    import json
                    import os
                    import requests
                subscription_key = os.environ['BING_SEARCH_V7_SUBSCRIPTION_KEY']
                endpoint = "https://api.bing.microsoft.com/v7.0/search"
                # Query term(s) to search for.
                queries = ["Insert your query list here"]

                headers = { 'Ocp-Apim-Subscription-Key': subscription_key }
                # Call the API
                for query in queries:
                    try:
                        params = { 'q': query }
                        response = requests.get(endpoint, headers=headers, params=params)
                        response.raise_for_status()
                        print("The search results are:")
                        print(response.json()['webPages']['value'][0]['snippet'])
                    except Exception as ex:
                        raise ex
                    ```<\\execute>. and you will got the search result
                    WARNING: 1. Thses enironment is not a jupyter notebook. Please use print(df.head()) instead of df.head(), other jupyer outputs  also need print out. 2. Put the code you want to execute in only one snippet!!!'''
    
        transition_conditions = ""
        for transition in self.transitions:
            if transition['from_state'] in self.states and self.states[transition['from_state']]['agent_id'] == agent['agent_id']:
                transition_conditions += f"- If {transition['condition']}, output `<STATE_TRANS>: {transition['to_state']}`.\n"

        transition_conditions += "- If no conditions are met, output `<STATE_TRANS>: None`.\n DO NOT WRITE THIS IN THE CODE SNIPPET!"

        return agent['system_prompt'] + tools_description + "\n" + transition_conditions

    def get_next_state(self, current_state, output):
        # Same priority as upstream (first matching transition in FSM order), but tolerant of tag formatting.
        mentioned = set(STATE_TRANS_RE.findall(output))
        for transition in self.transitions:
            if transition['from_state'] == current_state and transition['to_state'] in mentioned:
                return transition['to_state']
        return None

    def transition_options(self, state_id):
        options = [f"- `<STATE_TRANS>: {t['to_state']}` if {t['condition']}"
                   for t in self.transitions if t['from_state'] == state_id]
        return (f"You are in state {state_id}. When this step is complete, end your reply with exactly one of:\n"
                + "\n".join(options) + "\n")

    def run_agent(self, state_id, input_data=None, max_transitions=10, transition_count=0, ini_flag=0):
        # get the current state and agent
        self.running_log += f"\n\n\nCurrent state id: {state_id}\n"
        self.current_state_id = state_id  # 更新当前状态id
        self.write_current_state()  # 写入当前状态id
        self.write_log()  # 自动保存日志
        state = self.states[state_id]
        agent = self.agents[state['agent_id']]
        self.running_log += f"\n\n\nCurrent agent: {agent['name']}\n"
        self.write_log()  # 自动保存日志
        llm = self.llms[agent['agent_id']]
        if state['is_initial'] and ini_flag == 0:
            instruction = state['instruction'] + "\n\nThe user input is:\n" + input_data
            for all_llm in self.llms.values():
                all_llm.add_message("The user input is:\n" + input_data)
        elif ini_flag == 0:
            instruction = state['instruction']
        self.running_log += f"\n\n\nCurrent instruction: {instruction}\n"
        self.write_log()  # 自动保存日志
        if state['is_final']:
            # Final states return the first reply without running tools, so code here would be submitted unexecuted.
            instruction += ("\n\nThis is the final step: do not write code. Write the final answer in plain text "
                            "after <|submit|>.\n")
        else:
            instruction += "\n\n" + self.transition_options(state_id)
            instruction += "If you need a tool, use it first and wait for its result before choosing the transition.\n"
            if "code_interpreter" in agent['tools']:
                instruction += CODE_TOOL_PROMPT
        conversation_count = 0
        while conversation_count < self.max_turns_per_state:
            output = llm.chat(instruction)
            print("========INSTRUCTION==============")
            print(instruction)
            print("======================")
            print(agent['name'],":\n",output)
            #if state['is_final']:
            #    return output
            if not output:
                output = " "
            if "<|submit|>" in output or state['is_final']:
                self.running_log += f"\n\n\n<|completed|>\nComplete final state. Task completed, result is:\n {output}\n"
                self.current_state_id = None  # 测试完成，清空当前状态
                self.write_current_state()  # 写入当前状态
                self.write_log()  # 自动保存日志
                try:
                    return output.split("<|submit|>")[1]
                except:
                    return output
            next_state_id = self.get_next_state(state_id, output)
            self.running_log += f"\n\n{output}\n\n"
            #print("=======CheckPoint=======")
            #print(next_state_id)
            action = self.extract_action(output)
            if action:
                result = self.codeinterpreter(action)
                instruction = (f"Action result is :\n {result}\n(If the result is blank, you forgot print(). "
                               "If it is an error, fix the code and run it again.) Once the step is complete, report the "
                               "information the next agent needs.\n" + self.transition_options(state_id))
                self.running_log += f"\n\n\nAction result is :\n {result}\n"
                self.write_log()  # 自动保存日志
                self.current_state_id = state_id  # 保持当前状态id不变
                self.write_current_state()  # 写入当前状态id
                conversation_count += 1
                self.write_log()  # 自动保存日志
                continue
            if next_state_id:
                self.running_log += f"\n\n\nTransition to next state: {next_state_id}\n"
                self.write_log()  # 自动保存日志
                self.current_state_id = next_state_id  # 更新当前状态id
                self.write_current_state()  # 写入当前状态id
                transition_count += 1
                self.write_log()  # 自动保存日志
                if transition_count >= max_transitions:
                    return output
                info = self.extract_info(output)
                for listener_id in self.listeners[state_id]:
                    listener_llm = self.llms[listener_id]
                    listener_llm.add_message("Message from " + agent["name"] + "\n" + info)
                return self.run_agent(next_state_id, info, max_transitions, transition_count)
            else:
                instruction = ("Your reply did not contain a valid transition for this state. If the step is not finished, "
                               "finish it now (run any code you only described). Then " + self.transition_options(state_id))
                self.running_log += f"\n\n\nNo next state detected, instruction updated to: {instruction}\n"
                self.write_log()  # 自动保存日志
            conversation_count += 1
            # What about Memroy? Any Method to arrange the memory? sometimes too long. 
            # Maybe we can use the tool to clear the memory?
            # Or some RAG method?

        return output
    

    def extract_info(self, output):
        start_tag = "<INFO>"
        end_tag = "</INFO>"
        start_index = output.find(start_tag) + len(start_tag)
        end_index = output.find(end_tag)
        return output#[start_index:end_index]

    def extract_action(self, output):
        try:
            # Last <execute> block's fenced code, kept verbatim (upstream deleted every "python" substring
            # and truncated the code at any <STATE_TRANS>, which produced syntax errors).
            blocks = EXECUTE_RE.findall(output)
            action = blocks[-1] if blocks and blocks[-1].strip() else None
            if "<file_write>" in output:
                file_writes = output.split("<file_write>")[1:]
                for file_write in file_writes:
                    file_write = file_write.split("</file_write>")[0]
                    file_path_content = file_write.split("CONTENT:", 1)
                    if len(file_path_content) == 2:
                        file_path = file_path_content[0].split("FILE_PATH:")[-1].strip()
                        file_content = file_path_content[1].rstrip()  # 使用 rstrip() 去掉结尾的换行符
                        with open(file_path, "w") as f:
                            f.write(file_content)
                action = None
        except:
            action = None
        return action

    def save(self, filename):
        data = {
            "agents": self.agents_json,
            "states": self.states_json
        }
        with open(filename, 'w') as f:
            json.dump(data, f)

    @classmethod
    def load_from_file(cls, filename):
        with open(filename, 'r') as f:
            data = json.load(f)
        return cls(data['agents'], data['states'])

    def start(self, user_input, max_transitions=10):
        # 重置运行日志
        self.running_log = ""
        # 清空之前的日志文件
        self.clear_log()
        
        # 记录任务开始前的token消耗
        initial_costs = {agent_id: llm.get_token_cost() for agent_id, llm in self.llms.items()}
        
        initial_state = [state for state in self.states.values() if state['is_initial']][0]
        self.running_log += f"Task to be solved:\n{user_input}\n"
        self.write_log()  # 自动保存日志
        
        # 运行任务
        result = self.run_agent(initial_state['state_id'], user_input, max_transitions)
        
        # 计算总成本 (任务结束后的成本 - 开始前的成本)
        total_cost = 0
        for agent_id, llm in self.llms.items():
            final_cost = llm.get_token_cost()
            cost_diff = final_cost - initial_costs[agent_id]
            total_cost += cost_diff
        
        print("----------Total cost:----------", total_cost)
        return result, total_cost

    def load(self, filename):
        with open(filename, 'r') as f:
            data = json.load(f)

        self.agents_json = data['agents']
        self.states_json = data['states']
        self.agents = {agent['agent_id']: agent for agent in self.agents_json}
        self.states = {state['state_id']: state for state in self.states_json['states']}
        self.transitions = self.states_json['transitions']
        self.listeners = {state['state_id']: state.get('listener', []) for state in self.states_json['states']}

        self.llms = {}
        self.initialize_agents()

    def get_running_log(self):
        return self.running_log

    def write_current_state(self):
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        state_path = os.path.join(WORKSPACE_DIR, 'current_state.json')
        state_data = {'state_id': self.current_state_id}
        try:
            with open(state_path, 'w') as f:
                json.dump(state_data, f)
        except Exception as e:
            print(f'Error writing current state: {e}')

    def write_log(self):
        """
        自动将当前的运行日志保存到 running_log.log 文件中
        """

        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        log_path = os.path.join(WORKSPACE_DIR, 'running_log.log')
        try:
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(self.running_log)
        except Exception as e:
            print(f'写入日志时出错: {e}')

    def clear_log(self):
        """
        清空 running_log.log 文件内容
        """
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        log_path = os.path.join(WORKSPACE_DIR, 'running_log.log')
        try:
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write('')
        except Exception as e:
            print(f'清空日志时出错: {e}')