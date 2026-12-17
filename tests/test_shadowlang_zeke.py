from collections import Counter

from src.shadowlang.ir import Compiler, InstructionKind
from src.shadowlang.parser import Parser
from src.shadowlang.sem import Analyzer
from src.shadowlang.tokenizer import Tokenizer


def test_tokenize_parse_sem_compile_zeke(zeke_text):
    toks = Tokenizer().tokenize(zeke_text, filename="All_Zeke-Eloise_quests.txt")
    assert len(toks) > 10000
    stmts = Parser(toks).parse()
    assert stmts
    an = Analyzer(stmts)
    an.analyze_program()
    prog = Compiler(analyzer=an).compile()
    assert len(prog) > 1000
    kinds = Counter(i.kind for i in prog)
    assert kinds[InstructionKind.shadow_call] > 0 and kinds[InstructionKind.kill] >= 1


def test_instructions_carry_source_lines(zeke_text):
    prog = Compiler.from_text(zeke_text).compile()
    with_line = [i for i in prog if i.line]
    assert len(with_line) / len(prog) > 0.95
    assert max(i.line for i in with_line) <= len(zeke_text.splitlines())


def test_vm_implements_every_instruction_and_command_in_script(zeke_text):
    import inspect
    from src.shadowlang import vm
    src = inspect.getsource(vm)
    prog = Compiler.from_text(zeke_text).compile()
    for k in {i.kind for i in prog}:
        assert f"InstructionKind.{k.name}" in src, f"VM lacks instruction {k.name}"
    for name in {i.data[1] for i in prog if i.kind == InstructionKind.shadow_call}:
        assert f'case "{name}"' in src, f"VM lacks command {name}"


def test_restart_bot_keeps_program():
    import asyncio
    from src.shadowlang import vm as vmmod
    prog = Compiler.from_text("###shadow_expertmode\nrestart_bot\n").compile()
    orig = vmmod.upgrade_clients
    vmmod.upgrade_clients = lambda c: c
    try:
        v = vmmod.VM([])
    finally:
        vmmod.upgrade_clients = orig
    v.program = prog
    v.running = True
    async def two_steps():
        await v.step()
        await v.step()  # used to raise IndexError: reset() had emptied the program
    asyncio.run(two_steps())
    assert v.program, "restart_bot must not wipe the loaded program"
