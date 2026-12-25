"""What a plan may be made of.

A plan is a program, and most of what JMeter can put in one either sends a request
to a host this product reads and checks, or sends nothing. Two kinds do neither:

- **Contained.** A script, a database connection, a mail. Nothing in the plan says
  where it goes, so the run's own network limits decide.
- **Not known here.** A plugin's element, a program to start, another plan to load.
  Refused, unless an administrator has permitted that element by its name.

The names are JMeter's own, from `saveservice.properties` in 5.6.3.
"""

from __future__ import annotations

import re

HTTP_SAMPLERS = {
    "HTTPSamplerProxy",
    "HTTPSampler",
    "HTTPSampler_",
    "HTTPSampler2",
    "AjpSampler",
    "SoapSampler",
}
# Samplers that open a connection to a host named by one property.
SERVER_PROPS = {
    "TCPSampler": ("tcp", "TCPSampler.server"),
    "FTPSampler": ("ftp", "FTPSampler.server"),
    "SmtpSampler": ("smtp", "SMTPSampler.server"),
    "LDAPSampler": ("ldap", "servername"),
    "LDAPExtSampler": ("ldap", "servername"),
}

_SCRIPT = "runs a script"
_DATABASE = "opens a database connection"
_QUEUE = "sends messages to a broker"
_CLASS = "runs a Java class from the classpath"

CONTAINED = {
    **{
        f"{prefix}{kind}": _SCRIPT
        for prefix in ("JSR223", "BeanShell", "BSF")
        for kind in (
            "Assertion",
            "Listener",
            "PostProcessor",
            "PreProcessor",
            "Sampler",
            "Timer",
        )
    },
    "JDBCDataSource": _DATABASE,
    "JDBCSampler": _DATABASE,
    "JDBCPreProcessor": _DATABASE,
    "JDBCPostProcessor": _DATABASE,
    "BoltConnectionElement": _DATABASE,
    "BoltSampler": _DATABASE,
    "JMSSampler": _QUEUE,
    "PublisherSampler": _QUEUE,
    "SubscriberSampler": _QUEUE,
    "JavaSampler": _CLASS,
    "JUnitSampler": _CLASS,
    "AccessLogSampler": "replays the addresses in a log file",
    "MailReaderSampler": "reads mail from a server",
    "MailerResultCollector": "sends mail",
    "BackendListener": "sends results somewhere of its own",
}

# Not a mistake to know these and still refuse them: what they do is not in the plan.
REFUSED = {
    "SystemSampler": "starts an operating-system process",
    "IncludeController": "loads another plan that was not checked",
}

PLAIN = {
    "TestPlan", "WorkBench", "TestFragmentController",
    # Thread groups
    "ThreadGroup", "SetupThreadGroup", "PostThreadGroup", "OpenModelThreadGroup",
    # Controllers
    "CriticalSectionController", "ForeachController", "GenericController", "IfController",
    "InterleaveControl", "LoopController", "ModuleController", "OnceOnlyController",
    "OpenModelThreadGroupController", "RandomController", "RandomOrderController",
    "RecordingController", "RunTime", "SwitchController", "ThroughputController",
    "TransactionController", "WhileController",
    # Configuration
    "Arguments", "AuthManager", "CacheManager", "ConfigTestElement", "CookieManager",
    "CounterConfig", "CSVDataSet", "DNSCacheManager", "HeaderManager", "JavaConfig",
    "KeystoreConfig", "LoginConfig", "RandomVariableConfig",
    # Timers
    "ConstantThroughputTimer", "ConstantTimer", "GaussianRandomTimer", "PoissonRandomTimer",
    "PreciseThroughputTimer", "SyncTimer", "UniformRandomTimer",
    # Before and after a request
    "AnchorModifier", "BoundaryExtractor", "DebugPostProcessor", "HtmlExtractor",
    "JMESPathExtractor", "JSONPostProcessor", "ParamModifier", "RegExUserParameters",
    "RegexExtractor", "ResultAction", "SampleTimeout", "URLRewritingModifier",
    "UserParameterModifier", "UserParameters", "XPath2Extractor", "XPathExtractor",
    # Assertions
    "CompareAssertion", "DurationAssertion", "HTMLAssertion", "JMESPathAssertion",
    "JSONPathAssertion", "MD5HexAssertion", "ResponseAssertion", "SMIMEAssertion",
    "SizeAssertion", "XMLAssertion", "XMLSchemaAssertion", "XPath2Assertion", "XPathAssertion",
    # Listeners that write to the screen or to a file
    "ResultCollector", "ResultSaver", "Summariser",
    # Samplers that touch no network, and the recorder, which does nothing in a run
    "DebugSampler", "HttpMirrorControl", "ProxyControl", "TestAction",
}  # fmt: skip

KNOWN = PLAIN | HTTP_SAMPLERS | SERVER_PROPS.keys() | CONTAINED.keys() | REFUSED.keys()

# ${__groovy(...)}: a script in a field that looks like a value.
SCRIPT_FUNCTION = re.compile(r"\$\{__(groovy|BeanShell|javaScript|jexl2|jexl3)\(")

# JMeter's own classes, by the names they are saved under when it is not the class's.
_SAVED_AS = {
    "DataSourceElement": "JDBCDataSource",
    "HTTPSampler": "HTTPSampler_",
    "JSONPostProcessor": "JSONPostProcessor",
}


def element_name(testclass: str) -> str:
    """JMeter takes a class's full name wherever it takes the short one, so they
    have to be one element here as well."""
    if not testclass.startswith("org.apache.jmeter."):
        return testclass
    short = testclass.rsplit(".", 1)[-1]
    return _SAVED_AS.get(short, short)


def is_known(name: str) -> bool:
    return name in KNOWN


def why_refused(name: str) -> str | None:
    """None when it needs nobody's permission."""
    if name in REFUSED:
        return REFUSED[name]
    return None if is_known(name) else "is not an element Plimsoll knows"
