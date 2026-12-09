"""Run real prompt classifications through the local Ollama model."""

import unittest

from globe.greeting import GREETING_REPLIES, Intent, handle_prompt


PROMPTS_BY_INTENT = {
    Intent.GREETING: (
        "Hello",
        "Hi",
        "Hey there!",
        "Good morning",
        "Good afternoon.",
        "Good evening!",
        "Hello, Globe!",
        "How are you?",
        "Hi! How are you doing today?",
        "Hey, how's it going?",
        "Hello there 😊",
        "HELLO!!",
        "  Hi there!  ",
        "Howdy!",
        "Hiya!",
        "Greetings!",
        "Yo, Globe!",
        "Hi,\nhope you're doing well.",
        "Bonjour !",
        "¡Hola!",
    ),
    Intent.ROUTING_REQUEST: (
        "Find me the cheapest route.",
        "I want to go to Madrid.",
        "How can I get to Barcelona?",
        "Hi, find me a train to Barcelona tomorrow.",
        "Good morning! What's the fastest way from Madrid to Seville?",
        "Train from Ciudad Real to Barcelona, arriving by 18:00.",
        "Find a bus from Valencia that leaves after 09:00.",
        "Can I get from Bilbao to Santander without changing buses?",
        "Show me flights from Paris to Lisbon next Friday.",
        "I need a connection through Madrid on the way to Barcelona.",
        "What's the last train from Madrid to Toledo tonight?",
        "Compare bus and train routes between Granada and Málaga.",
        "Please find a route to Córdoba with no flights.",
        "Need to get to Zaragoza tomorrow.",
        "Is there a direct train from Ciudad Real to Barcelona?",
        "how do i get to barclona from madrd?",
        "¡Hola! ¿Cómo llego a Barcelona desde Madrid?",
        "  Hey!\nFind a train from Madrid to León before noon.  ",
        "I need to get to Sevilla from Cádiz by 11:30 tomorrow.",
        "Which is cheaper for getting from Barcelona to Valencia, the train or the bus?",
    ),
    Intent.NON_ROUTING_REQUEST: (
        "What is Barcelona famous for?",
        "Hi, can you solve this equation?",
        "What is 17 times 23?",
        "Write a two-line poem about the sea.",
        "What's the capital of Portugal?",
        "How do I reset my password?",
        "Explain photosynthesis in plain English.",
        "Hi, what's the weather in Barcelona tomorrow?",
        "Tell me a joke.",
        "Translate 'good evening' into Spanish.",
        "What language do people speak in Madrid?",
        "Who wrote Don Quixote?",
        "What's the history of high-speed trains in Spain?",
        "Good morning! Can you help me make pancakes?",
        "Is the Prado Museum open on Mondays?",
        "How much flour goes into a basic pizza dough?",
        "What's the difference between HTTP GET and POST?",
        "Recommend a book about the planets.",
        "  Hello!\nCan you explain how rainbows form?  ",
        "¡Hola! ¿Cuál es la capital de Francia?",
    ),
}


class GreetingIntentCase(unittest.TestCase):
    def __init__(self, expected_intent: Intent, prompt: str):
        super().__init__("check_intent")
        self.expected_intent = expected_intent
        self.prompt = prompt

    def __str__(self) -> str:
        return f"{self.expected_intent} for {self.prompt!r}"

    def check_intent(self) -> None:
        result = handle_prompt(self.prompt)
        self.assertEqual(result.intent, self.expected_intent)

        if self.expected_intent is Intent.GREETING:
            self.assertIn(result.reply, GREETING_REPLIES)
            self.assertIsNone(result.prompt_for_agent)
        else:
            self.assertIsNone(result.reply)
            self.assertEqual(result.prompt_for_agent, self.prompt)


def load_tests(loader, suite, pattern):
    """Report each prompt as an individual test."""
    for intent, prompts in PROMPTS_BY_INTENT.items():
        for prompt in prompts:
            suite.addTest(GreetingIntentCase(intent, prompt))
    return suite
