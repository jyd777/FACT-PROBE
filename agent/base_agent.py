"""
BaseAgent: 所有Agent的基类
提供通用的LLM调用、JSON解析、黑板读写等能力
"""

import json
import re
import time
import os
import threading
from collections import deque
from typing import Any, Dict, Optional, Tuple

try:
    from openai import OpenAI
except ImportError:
    raise ImportError("请安装openai库: pip install openai")

try:
    import httpx
except ImportError:
    httpx = None


# 默认 API 配置
DEFAULT_API_KEY = ''
DEFAULT_BASE_URL = ''
DEFAULT_MAX_TOKENS = 32768

# 全局请求限流（所有线程共享）：滑动 60s 窗口内最多 N 次
_RPM_LOCK = threading.Lock()
_RPM_TIMESTAMPS = deque()


def _get_max_requests_per_minute() -> Optional[int]:
    """
    从环境变量读取每分钟最大请求数：
    - FINBENCH_MAX_REQUESTS_PER_MINUTE
    """
    raw = os.environ.get("FINBENCH_MAX_REQUESTS_PER_MINUTE")
    if not raw:
        return None
    try:
        v = int(str(raw).strip())
    except ValueError:
        return None
    return v if v > 0 else None


def _get_default_max_tokens() -> int:
    """
    从环境变量读取默认 max_tokens：
    - FINBENCH_MAX_TOKENS
    若未设置/非法，则回退 DEFAULT_MAX_TOKENS。
    """
    raw = os.environ.get("FINBENCH_MAX_TOKENS")
    if not raw:
        return int(DEFAULT_MAX_TOKENS)
    try:
        v = int(str(raw).strip())
        return v if v > 0 else int(DEFAULT_MAX_TOKENS)
    except Exception:
        return int(DEFAULT_MAX_TOKENS)


def _acquire_rpm_slot(max_rpm: Optional[int]) -> None:
    """阻塞直到允许发起一次请求。"""
    if not max_rpm:
        return
    while True:
        now = time.time()
        with _RPM_LOCK:
            # 清理 60s 前的记录
            while _RPM_TIMESTAMPS and _RPM_TIMESTAMPS[0] <= now - 60.0:
                _RPM_TIMESTAMPS.popleft()
            if len(_RPM_TIMESTAMPS) < max_rpm:
                _RPM_TIMESTAMPS.append(now)
                return
            sleep_s = (_RPM_TIMESTAMPS[0] + 60.0) - now
        if sleep_s > 0:
            time.sleep(min(sleep_s, 1.0))
        else:
            time.sleep(0.05)


class BaseAgent:
    """
    Agent基类，封装通用的LLM交互逻辑。

    子类只需实现:
      - name: agent名称
      - run(): 具体的执行逻辑
    """

    name: str = "BaseAgent"

    def __init__(
        self,
        model: str = "deepseek-v3-huawei-910b",
        api_key: str = None,
        base_url: str = None,
        temperature: float = 0.1,
        max_tokens: Optional[int] = None,
        timeout_s: float = 300.0,
        verify_ssl: bool = False,
        trust_env: bool = True,
    ):
        """
        初始化Agent基类

        Args:
            model: 使用的LLM模型名称
            api_key: OpenAI API密钥，为None则使用默认值
            base_url: OpenAI API基础URL，为None则使用默认值
            temperature: LLM生成温度
            timeout_s: HTTP超时时间（秒）
            verify_ssl: 是否验证SSL证书
            trust_env: 是否信任环境变量中的代理设置
        """
        self.model = model
        self.temperature = temperature
        self.max_tokens = int(max_tokens) if (max_tokens is not None) else _get_default_max_tokens()
        if self.max_tokens <= 0:
            self.max_tokens = _get_default_max_tokens()

        # 累计 token / 延迟统计
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._total_latency_ms = 0.0
        self._call_count = 0
        self._call_records: list = []  # 每次调用的详细记录
        self.api_key = api_key or DEFAULT_API_KEY
        self.base_url = base_url or DEFAULT_BASE_URL

        # 清理 base_url
        if isinstance(self.base_url, str):
            self.base_url = self.base_url.rstrip()
            if self.base_url.endswith("/chat/completions"):
                self.base_url = self.base_url[: -len("/chat/completions")]
            self.base_url = self.base_url.rstrip("/")

        # 构建 HTTP 客户端
        http_client = None
        needs_custom = (not verify_ssl) or (not trust_env)

        if httpx is not None and needs_custom:
            http_client_kwargs = {
                'verify': verify_ssl,
                'trust_env': trust_env,
                'timeout': timeout_s if timeout_s else 600.0,
            }
            http_client = httpx.Client(**http_client_kwargs)

        # 构建 OpenAI 客户端
        client_kwargs = {
            'api_key': self.api_key,
            'base_url': self.base_url,
        }
        if http_client is not None:
            client_kwargs['http_client'] = http_client

        self.client = OpenAI(**client_kwargs)

    def _api_url(self) -> str:
        """返回当前使用的 chat completions 请求完整 URL"""
        base = (self.base_url or "").rstrip("/")
        return f"{base}/chat/completions" if base else ""

    # ------------------------------------------------------------------
    # LLM 调用
    # ------------------------------------------------------------------
    def call_llm(self, prompt: str, temperature: float = None) -> str:
        """
        调用LLM并返回原始文本响应

        Args:
            prompt: 用户prompt
            temperature: 生成温度，为None则使用实例默认值

        Returns:
            str: LLM返回的文本内容

        Raises:
            RuntimeError: 当API调用失败时
        """
        temp = temperature if temperature is not None else self.temperature
        # 全局限流：所有 LLM 请求合并计数
        _acquire_rpm_slot(_get_max_requests_per_minute())

        start_time = time.time()
        api_url = self._api_url()

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temp,
                max_tokens=self.max_tokens,
            )
        except Exception as e:
            # 尝试从异常中取出 HTTP 状态码并打印 URL
            status_code = None
            if hasattr(e, "status_code"):
                status_code = e.status_code
            elif getattr(e, "response", None) is not None:
                status_code = getattr(e.response, "status_code", None)
            status_str = f"HTTP {status_code}" if status_code is not None else "HTTP error"
            print(f"[{self.name}] API 请求失败 | URL: {api_url} | {status_str} | {type(e).__name__}: {e}")
            raise

        latency_ms = (time.time() - start_time) * 1000

        if not response or not response.choices or not response.choices[0].message:
            raise RuntimeError(f"[{self.name}] LLM API响应无效")

        content = response.choices[0].message.content
        if not content:
            raise RuntimeError(f"[{self.name}] LLM返回的content为空")

        # 记录调用信息（含请求 URL 与 HTTP 状态）
        usage = response.usage
        self._log_llm_call(
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=latency_ms,
            api_url=api_url,
            http_status=200,
        )

        return content.strip()

    def _log_llm_call(
        self,
        input_tokens: int,
        output_tokens: int,
        latency_ms: float,
        api_url: str = "",
        http_status: Optional[int] = None,
    ):
        """记录LLM调用信息，子类可覆写以接入自定义日志/成本系统"""
        # 累计统计
        self._total_input_tokens += input_tokens
        self._total_output_tokens += output_tokens
        self._total_latency_ms += latency_ms
        self._call_count += 1
        self._call_records.append({
            "agent": self.name,
            "call_idx": self._call_count,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": round(latency_ms, 1),
            "api_url": api_url,
            "http_status": http_status,
        })

        status_str = f"HTTP {http_status}" if http_status is not None else "HTTP ?"
        print(
            f"[{self.name}] LLM调用完成 | "
            f"URL: {api_url} | {status_str} | "
            f"输入tokens: {input_tokens}, 输出tokens: {output_tokens}, "
            f"耗时: {latency_ms:.0f}ms"
        )

    def get_token_usage(self) -> Dict[str, Any]:
        """返回当前 Agent 的累计 token 使用情况"""
        return {
            "agent": self.name,
            "call_count": self._call_count,
            "input_tokens": self._total_input_tokens,
            "output_tokens": self._total_output_tokens,
            "total_tokens": self._total_input_tokens + self._total_output_tokens,
            "latency_ms": round(self._total_latency_ms, 1),
            "calls": list(self._call_records),
        }

    # ------------------------------------------------------------------
    # JSON 解析
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_agent_json_keys(json_str: str) -> str:
        """
        后检查：将 Agent2A/2B 常误写的英文键名替换为规范的中文键名，避免解析失败。
        只替换作为 key 出现的 token（即紧接在引号后、且后面有 : 的），不替换字符串值里的内容。
        """
        # "input" 键 -> "输入"（Agent 常把「输入」写成 input）
        json_str = re.sub(r'"input"\s*:', '"输入":', json_str)
        # "output" 键 -> "输出"
        json_str = re.sub(r'"output"\s*:', '"输出":', json_str)
        # "output_type" 键 -> "输出类型"
        json_str = re.sub(r'"output_type"\s*:', '"输出类型":', json_str)
        return json_str

    @staticmethod
    def parse_json(raw: str) -> Tuple[bool, Optional[Any], Optional[str]]:
        """
        鲁棒地从LLM返回的文本中提取JSON对象

        Args:
            raw: LLM返回的原始文本

        Returns:
            (success, parsed_data, error_msg)
        """
        def _parse(s: str):
            normalized = BaseAgent._normalize_agent_json_keys(s)
            return json.loads(normalized)

        # 策略1: 尝试提取 ```json ... ``` 代码块
        json_block = re.search(r'```json\s*(\{.*?\})\s*```', raw, re.DOTALL)
        if json_block:
            try:
                return True, _parse(json_block.group(1)), None
            except json.JSONDecodeError:
                pass

        # 策略2: 尝试提取 ``` ... ``` 代码块
        code_block = re.search(r'```\s*(\{.*?\})\s*```', raw, re.DOTALL)
        if code_block:
            try:
                return True, _parse(code_block.group(1)), None
            except json.JSONDecodeError:
                pass

        # 策略3: 尝试直接找最外层的 { ... }
        brace_match = re.search(r'\{.*\}', raw, re.DOTALL)
        if brace_match:
            try:
                return True, _parse(brace_match.group(0)), None
            except json.JSONDecodeError as e:
                # 策略4: 简单修复（尾部逗号、单引号等）
                fixed = brace_match.group(0)
                fixed = re.sub(r',\s*([}\]])', r'\1', fixed)    
                fixed = re.sub(r"'([^']*)':", r'"\1":', fixed)   
                fixed = re.sub(r":\s*'([^']*)'", r': "\1"', fixed)  
                fixed = BaseAgent._normalize_agent_json_keys(fixed)
                try:
                    return True, json.loads(fixed), None
                except json.JSONDecodeError as e2:
                    return False, None, f"JSON解析失败: {e2}\n原始内容前500字符: {raw[:500]}"

        return False, None, f"未在LLM响应中找到JSON对象。原始内容前500字符: {raw[:500]}"

    # ------------------------------------------------------------------
    # LLM 修复 JSON
    # ------------------------------------------------------------------
    def fix_json_with_llm(self, broken_json: str) -> Tuple[bool, Optional[Any], Optional[str]]:
        """
        当 JSON 解析失败时，调用 LLM 来修复损坏的 JSON 字符串。

        Args:
            broken_json: 解析失败的原始 LLM 响应文本

        Returns:
            (success, parsed_data, error_msg)
        """
        fix_prompt = (
            "以下文本应该是一个合法的 JSON 对象，但它存在格式错误导致无法被解析。\n"
            "请你修复它，只输出修复后的合法 JSON，不要输出任何其他内容（不要用 ```json 包裹）。\n"
            "注意：\n"
            "- 修复格式错误（如缺少引号、逗号、括号不匹配、转义字符错误等）\n"
            "- 不要改变原始内容的语义和数据\n"
            "- 如果代码字段中包含换行，请确保用 \\n 正确转义\n"
            "- 确保所有字符串值中的双引号都已用 \\ 转义\n\n"
            "需要修复的文本:\n"
            f"{broken_json}"
        )
        try:
            print(f"[{self.name}] 正在用LLM修复JSON...")
            fixed_text = self.call_llm(fix_prompt)
            success, parsed, error = self.parse_json(fixed_text)
            if success:
                print(f"[{self.name}] ✓ LLM成功修复了JSON")
                return True, parsed, None
            else:
                return False, None, f"LLM修复JSON后仍无法解析: {error}"
        except Exception as e:
            return False, None, f"LLM修复JSON时出错: {e}"

    # ------------------------------------------------------------------
    # 带重试的 LLM 调用 + JSON 解析（核心入口）
    # ------------------------------------------------------------------
    def call_llm_and_parse(
        self,
        prompt: str,
        temperature: float = None,
        max_attempts: int = 2,
    ) -> Any:
        """
        调用 LLM 并解析 JSON 响应，内置重试与 LLM JSON 修复逻辑。

        流程:
          1. 第 1 次尝试: call_llm -> parse_json
          2. 若失败（超时/异常/JSON解析错误），第 2 次尝试: call_llm -> parse_json
          3. 若两次都因 JSON 解析失败，用 LLM 修复最后一次的原始响应 -> parse_json

        Args:
            prompt: 用户prompt
            temperature: 生成温度
            max_attempts: 最大重试次数（默认2）

        Returns:
            解析后的 JSON 对象（dict / list）

        Raises:
            RuntimeError: 所有尝试都失败时
        """
        last_raw_response = None   # 保留最后一次的原始响应，用于 LLM 修复
        last_error = None

        for attempt in range(1, max_attempts + 1):
            # ------ 调用 LLM ------
            try:
                raw_response = self.call_llm(prompt, temperature=temperature)
            except Exception as e:
                last_error = f"第{attempt}次LLM调用异常: {e}"
                print(f"[{self.name}] {last_error}")
                continue  # 直接进入下一次重试

            # ------ 解析 JSON ------
            success, parsed, error = self.parse_json(raw_response)
            if success:
                if attempt > 1:
                    print(f"[{self.name}] ✓ 第{attempt}次尝试成功")
                return parsed

            # 解析失败，记录并继续
            last_raw_response = raw_response
            last_error = error
            print(f"[{self.name}] 第{attempt}次JSON解析失败: {error}")
            if attempt < max_attempts:
                print(f"[{self.name}] 将进行第{attempt + 1}次尝试...")

        # ------ 两次都失败了，尝试用 LLM 修复 JSON ------
        if last_raw_response:
            print(f"[{self.name}] 两次尝试均失败，尝试用LLM修复JSON...")
            success, parsed, fix_error = self.fix_json_with_llm(last_raw_response)
            if success:
                return parsed
            last_error = f"JSON解析和LLM修复均失败。最后的修复错误: {fix_error}"

            # 输出完整原始响应，便于调试
            print(f"\n[{self.name}] ===== 完整原始LLM响应 (共{len(last_raw_response)}字符) =====")
            print(last_raw_response)
            print(f"[{self.name}] ===== 原始响应结束 =====\n")

        raise RuntimeError(f"[{self.name}] 解析LLM响应失败: {last_error}")

    # ------------------------------------------------------------------
    # 黑板读写（简单字典操作）
    # ------------------------------------------------------------------
    @staticmethod
    def write_to_blackboard(blackboard: Dict[str, Any], key: str, value: Any):
        """将数据写入黑板"""
        blackboard[key] = value

    @staticmethod
    def read_from_blackboard(blackboard: Dict[str, Any], key: str, default: Any = None) -> Any:
        """从黑板读取数据"""
        return blackboard.get(key, default)

    # ------------------------------------------------------------------
    # 子类需实现
    # ------------------------------------------------------------------
    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行Agent的核心逻辑（子类必须实现）

        Args:
            blackboard: 全局黑板，用于Agent间数据传递
            **kwargs: 其他参数

        Returns:
            Dict: Agent输出结果
        """
        raise NotImplementedError(f"{self.name} 必须实现 run() 方法")
