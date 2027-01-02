// bootstrap/irschema.cl : les classes de l'IR, ce que irload.cl lit le texte avec (#947).
//
// FICHIER GÉNÉRÉ par `python -m cpu_lang.irschema --write` depuis les dataclasses de
// src/cpu_lang/ir.py et syntax.py : ne pas le modifier à la main tant qu'elles existent
// (tests/test_irschema.py vérifie qu'il est à jour). Après le retrait du compilateur Python (#263),
// ir.py disparaît : ce fichier devient alors la source de vérité, modifié à la main, et le
// générateur est retiré.
//
// Chaque classe : ses champs dans l'ordre où irdump les écrit, xs_field(n, nom, type, défaut). Le
// type s'écrit comme en Python (`str | nil`, `tuple[int, ...]`, une classe ou un alias par son
// nom), le défaut comme irdump écrit cette valeur (`nil`, `0`, `"x86_64"`, `[]`, `(Imm 1)`), ""
// quand le champ n'en a pas. IrFunction dit en plus à partir de quel champ tous sont nommés
// (xs_named) et la version du format qui a apporté chaque groupe de champs (xs_version). Pour les
// messages d'irload.IrFormatError : xs_module donne le module des classes et des enums qui suivent,
// xs_required les champs sans défaut dans l'ordre du __init__ de la classe, quand ce n'est pas
// celui d'irdump.

import irarena

// le rang de chaque classe (XO_Classe) et de chacun de ses champs (XO_Classe_champ) : ce que
// ir.cl construit dans l'arène avec (xb_obj, xb_put)
const XO_Name = 0
const XO_Name_ident = 0
const XO_Imm = 1
const XO_Imm_value = 0
const XO_MemTerm = 2
const XO_MemTerm_name = 0
const XO_MemTerm_scale = 1
const XO_MemTerm_disp = 2
const XO_Mem = 3
const XO_Mem_terms = 0
const XO_Mem_size = 1
const XO_Mem_symbol = 2
const XO_Index = 4
const XO_Index_base = 0
const XO_Index_index = 1
const XO_Index_field = 2
const XO_Call = 5
const XO_Call_fn = 0
const XO_Call_arg = 1
const XO_Atomic = 6
const XO_Atomic_fn = 0
const XO_Atomic_args = 1
const XO_Atomic_order = 2
const XO_Atomic_role = 3
const XO_BinOp = 7
const XO_BinOp_op = 0
const XO_BinOp_lhs = 1
const XO_BinOp_rhs = 2
const XO_FnCall = 8
const XO_FnCall_fn = 0
const XO_FnCall_args = 1
const XO_FnCall_via = 2
const XO_FnCall_mode = 3
const XO_Try = 9
const XO_Try_call = 0
const XO_Try_line = 1
const XO_Try_profile = 2
const XO_Closure = 10
const XO_Closure_params = 0
const XO_Closure_body = 1
const XO_Closure_line = 2
const XO_Closure_captures = 3
const XO_Convert = 11
const XO_Convert_kind = 0
const XO_Convert_arg = 1
const XO_Convert_at = 2
const XO_AddrOf = 12
const XO_AddrOf_symbol = 0
const XO_AddrOf_tls = 1
const XO_FloatLit = 13
const XO_FloatLit_value = 0
const XO_FloatLit_kind = 1
const XO_StrLit = 14
const XO_StrLit_text = 0
const XO_Masked = 15
const XO_Masked_value = 0
const XO_Masked_mask = 1
const XO_Values = 16
const XO_Values_items = 0
const XO_Ref = 17
const XO_Ref_target = 0
const XO_Chained = 18
const XO_Chained_inner = 0
const XO_Chained_index = 1
const XO_Chained_field = 2
const XO_Range = 19
const XO_Range_base = 0
const XO_Range_lo = 1
const XO_Range_hi = 2
const XO_Assign = 20
const XO_Assign_target = 0
const XO_Assign_op = 1
const XO_Assign_value = 2
const XO_Assign_line = 3
const XO_Instr = 21
const XO_Instr_mnemonic = 0
const XO_Instr_operands = 1
const XO_Instr_line = 2
const XO_Instr_profile = 3
const XO_Instr_mode = 4
const XO_VarDecl = 22
const XO_VarDecl_name = 0
const XO_VarDecl_kind = 1
const XO_VarDecl_line = 2
const XO_VarDecl_pin = 3
const XO_VarDecl_init = 4
const XO_VarDecl_by_value = 5
const XO_VarDecl_where = 6
const XO_Expect = 23
const XO_Expect_metric = 0
const XO_Expect_op = 1
const XO_Expect_value = 2
const XO_Expect_line = 3
const XO_Expect_word = 4
const XO_Expect_uarch = 5
const XO_Expect_arg = 6
const XO_Expect_at = 7
const XO_Expect_per = 8
const XO_Cond = 24
const XO_Cond_lhs = 0
const XO_Cond_op = 1
const XO_Cond_rhs = 2
const XO_Cond_line = 3
const XO_Cond_signed = 4
const XO_BoolOp = 25
const XO_BoolOp_op = 0
const XO_BoolOp_lhs = 1
const XO_BoolOp_rhs = 2
const XO_Not = 26
const XO_Not_cond = 0
const XO_Bind = 27
const XO_Bind_name = 0
const XO_Bind_call = 1
const XO_Bind_line = 2
const XO_Loop = 28
const XO_Loop_body = 0
const XO_Loop_cond = 1
const XO_Loop_expects = 2
const XO_Loop_line = 3
const XO_Loop_role = 4
const XO_Loop_elements = 5
const XO_Loop_latch = 6
const XO_Loop_threaded = 7
const XO_Vectorized = 29
const XO_Vectorized_x86 = 0
const XO_Vectorized_neon = 1
const XO_Vectorized_line = 2
const XO_While = 30
const XO_While_cond = 0
const XO_While_body = 1
const XO_While_expects = 2
const XO_While_line = 3
const XO_While_vectorize = 4
const XO_While_threaded = 5
const XO_While_unroll = 6
const XO_For = 31
const XO_For_init = 0
const XO_For_cond = 1
const XO_For_step = 2
const XO_For_body = 3
const XO_For_expects = 4
const XO_For_line = 5
const XO_Await = 32
const XO_Await_call = 0
const XO_Await_cond = 1
const XO_Await_into = 2
const XO_Await_line = 3
const XO_Yield = 33
const XO_Yield_value = 0
const XO_Yield_line = 1
const XO_GenFor = 34
const XO_GenFor_var = 0
const XO_GenFor_call = 1
const XO_GenFor_body = 2
const XO_GenFor_expects = 3
const XO_GenFor_line = 4
const XO_Break = 35
const XO_Break_line = 0
const XO_Continue = 36
const XO_Continue_line = 0
const XO_BranchProfile = 37
const XO_BranchProfile_taken = 0
const XO_BranchProfile_pattern = 1
const XO_BranchProfile_expects = 2
const XO_BranchProfile_bounds = 3
const XO_BranchProfile_measured = 4
const XO_Label = 38
const XO_Label_name = 0
const XO_Label_line = 1
const XO_BoundsMode = 39
const XO_BoundsMode_mode = 0
const XO_BoundsMode_line = 1
const XO_OptPass = 40
const XO_OptPass_name = 0
const XO_OptPass_args = 1
const XO_OptPass_limits = 2
const XO_OptPass_contracts = 3
const XO_OptPass_made = 4
const XO_Limit = 41
const XO_Limit_name = 0
const XO_Limit_op = 1
const XO_Limit_value = 2
const XO_Limit_relative = 3
const XO_Limit_line = 4
const XO_OptMode = 42
const XO_OptMode_passes = 0
const XO_OptMode_line = 1
const XO_OverflowMode = 43
const XO_OverflowMode_mode = 0
const XO_OverflowMode_line = 1
const XO_Goto = 44
const XO_Goto_value = 0
const XO_Goto_labels = 1
const XO_Goto_line = 2
const XO_Goto_table = 3
const XO_Goto_base = 4
const XO_Goto_default = 5
const XO_LabelTable = 45
const XO_LabelTable_name = 0
const XO_LabelTable_labels = 1
const XO_LabelTable_line = 2
const XO_LabelTable_default = 3
const XO_If = 46
const XO_If_cond = 0
const XO_If_then = 1
const XO_If_orelse = 2
const XO_If_profile = 3
const XO_If_line = 4
const XO_If_expects = 5
const XO_If_cold = 6
const XO_If_comptime = 7
const XO_If_refusal = 8
const XO_If_block = 9
const XO_Arm = 47
const XO_Arm_values = 0
const XO_Arm_body = 1
const XO_Arm_line = 2
const XO_Arm_runs = 3
const XO_Arm_cold = 4
const XO_Match = 48
const XO_Match_value = 0
const XO_Match_arms = 1
const XO_Match_line = 2
const XO_Match_enum = 3
const XO_Match_total = 4
const XO_Match_missing = 5
const XO_Match_misuse = 6
const XO_Match_lower = 7
const XO_Match_assume = 8
const XO_Distribution = 49
const XO_Distribution_kind = 0
const XO_Distribution_args = 1
const XO_Distribution_symbol = 2
const XO_ComptimeFor = 50
const XO_ComptimeFor_var = 0
const XO_ComptimeFor_lo = 1
const XO_ComptimeFor_hi = 2
const XO_ComptimeFor_body = 3
const XO_ComptimeFor_line = 4
const XO_ComptimeFor_step = 5
const XO_ComptimeFor_others = 6
const XO_ComptimeFor_items = 7
const XO_ComptimeFor_of = 8
const XO_ComptimeLet = 51
const XO_ComptimeLet_name = 0
const XO_ComptimeLet_value = 1
const XO_ComptimeLet_line = 2
const XO_ComptimeLet_kind = 3
const XO_Iter = 52
const XO_Iter_kind = 0
const XO_Iter_seqs = 1
const XO_Iter_binds = 2
const XO_Iter_when = 3
const XO_Iter_k = 4
const XO_Reduction = 53
const XO_Reduction_target = 0
const XO_Reduction_var = 1
const XO_Reduction_lo = 2
const XO_Reduction_hi = 3
const XO_Reduction_options = 4
const XO_Reduction_body = 5
const XO_Reduction_line = 6
const XO_Reduction_expects = 7
const XO_Reduction_kind = 8
const XO_Reduction_source = 9
const XO_ForEach = 54
const XO_ForEach_var = 0
const XO_ForEach_lo = 1
const XO_ForEach_hi = 2
const XO_ForEach_options = 3
const XO_ForEach_body = 4
const XO_ForEach_line = 5
const XO_ForEach_expects = 6
const XO_ForEach_source = 7
const XO_ForEach_may_be_empty = 8
const XO_CallStmt = 55
const XO_CallStmt_call = 0
const XO_CallStmt_line = 1
const XO_Return = 56
const XO_Return_value = 0
const XO_Return_line = 1
const XO_Scope = 57
const XO_Scope_body = 0
const XO_Scope_line = 1
const XO_Scope_end = 2
const XO_Scope_expects = 3
const XO_SStack = 58
const XO_SStack_body = 0
const XO_SStack_line = 1
const XO_SStack_end = 2
const XO_Spawn = 59
const XO_Spawn_call = 0
const XO_Spawn_options = 1
const XO_Spawn_line = 2
const XO_Parallel = 60
const XO_Parallel_options = 0
const XO_Parallel_loop = 1
const XO_Parallel_line = 2
const XO_SpawnSite = 61
const XO_SpawnSite_line = 0
const XO_SpawnSite_function = 1
const XO_SpawnSite_stack = 2
const XO_SpawnSite_source = 3
const XO_SpawnSite_pin = 4
const XO_SpawnSite_caller = 5
const XO_Defer = 62
const XO_Defer_body = 0
const XO_Defer_line = 1
const XO_Assert = 63
const XO_Assert_value = 0
const XO_Assert_line = 1
const XO_Param = 64
const XO_Param_name = 0
const XO_Param_kind = 1
const XO_Param_line = 2
const XO_Param_pin = 3
const XO_Param_align = 4
const XO_Param_noalias = 5
const XO_Param_copy = 6
const XO_Param_check = 7
const XO_Param_layout = 8
const XO_Param_generic = 9
const XO_Param_mut = 10
const XO_Param_length = 11
const XO_Param_where = 12
const XO_Function = 65
const XO_Function_name = 0
const XO_Function_params = 1
const XO_Function_body = 2
const XO_Function_line = 3
const XO_Function_data = 4
const XO_Function_contents = 5
const XO_Function_ret = 6
const XO_Function_extern = 7
const XO_Function_variadic = 8
const XO_Function_module = 9
const XO_Function_source = 10
const XO_Function_expects = 11
const XO_Function_hot = 12
const XO_Function_only = 13
const XO_Function_scaled = 14
const XO_Function_scopes = 15
const XO_Function_inline = 16
const XO_Function_align_loops = 17
const XO_Function_same_as = 18
const XO_Function_sites = 19
const XO_Function_ret_where = 20
const XO_Function_ret_name = 21
const XO_Function_ranges = 22
const XO_Function_instance = 23
const XO_Function_closure = 24
const XO_Function_fused = 25
const XO_Function_generator = 26
const XO_Function_asynchronous = 27
const XO_Function_comptime = 28
const XO_Function_entry = 29
const XO_Function_base_only = 30
const XO_Function_own = 31
const XO_Function_counts = 32
const XO_Function_unsafe = 33
const XO_Function_trusted = 34
const XO_Function_unsafe_blocks = 35
const XO_Function_raw = 36
const XO_Function_safety = 37
const XO_Schedule = 66
const XO_Schedule_name = 0
const XO_Schedule_function = 1
const XO_Schedule_args = 2
const XO_Schedule_expects = 3
const XO_Schedule_line = 4
const XO_Schedule_only = 5
const XO_Schedule_module = 6
const XO_Test = 67
const XO_Test_name = 0
const XO_Test_body = 1
const XO_Test_line = 2
const XO_Global = 68
const XO_Global_name = 0
const XO_Global_kind = 1
const XO_Global_count = 2
const XO_Global_values = 3
const XO_Global_const = 4
const XO_Global_line = 5
const XO_Global_text = 6
const XO_Global_size = 7
const XO_Global_align = 8
const XO_Global_module = 9
const XO_Global_tls = 10
const XO_Global_guarded_by = 11
const XO_Global_sharing = 12
const XO_Struct = 69
const XO_Struct_name = 0
const XO_Struct_fields = 1
const XO_Struct_line = 2
const XO_Struct_expects = 3
const XO_Struct_union = 4
const XO_Struct_params = 5
const XO_Struct_numbers = 6
const XO_Struct_instance = 7
const XO_Struct_frame = 8
const XO_Struct_niche = 9
const XO_Distinct = 70
const XO_Distinct_name = 0
const XO_Distinct_base = 1
const XO_Distinct_line = 2
const XO_Enum = 71
const XO_Enum_name = 0
const XO_Enum_base = 1
const XO_Enum_variants = 2
const XO_Enum_line = 3
const XO_Enum_prefix = 4
const XO_Enum_shown = 5
const XO_Method = 72
const XO_Method_name = 0
const XO_Method_params = 1
const XO_Method_ret = 2
const XO_Method_line = 3
const XO_Interface = 73
const XO_Interface_name = 0
const XO_Interface_methods = 1
const XO_Interface_line = 2
const XO_Interface_params = 3
const XO_Impl = 74
const XO_Impl_interface = 0
const XO_Impl_type = 1
const XO_Impl_functions = 2
const XO_Impl_line = 3
const XO_Impl_params = 4
const XO_Applied = 75
const XO_Applied_function = 0
const XO_Applied_line = 1
const XO_Applied_what = 2
const XO_Applied_done = 3
const XO_Applied_effect = 4
const XO_Applied_after = 5
const XO_Applied_cost = 6
const XO_Applied_proof = 7
const XO_Applied_seconds = 8
const XO_Module = 76
const XO_Module_functions = 0
const XO_Module_schedules = 1
const XO_Module_target = 2
const XO_Module_uarch = 3
const XO_Module_globals = 4
const XO_Module_structs = 5
const XO_Module_enums = 6
const XO_Module_externs = 7
const XO_Module_imports = 8
const XO_Module_tests = 9
const XO_Module_distincts = 10
const XO_Module_interfaces = 11
const XO_Module_impls = 12
const XO_Module_generic_uses = 13
const XO_Module_budget = 14
const XO_Module_applied = 15
const XO_Module_spawns = 16
const XO_Module_path = 17
const XO_RegOp = 77
const XO_RegOp_name = 0
const XO_MemOp = 78
const XO_MemOp_base = 0
const XO_MemOp_index = 1
const XO_MemOp_scale = 2
const XO_MemOp_disp = 3
const XO_MemOp_size = 4
const XO_MemOp_symbol = 5
const XO_MemOp_segment = 6
const XO_ImmOp = 79
const XO_ImmOp_value = 0
const XO_LabelOp = 80
const XO_LabelOp_label = 0
const XO_LabelOp_extern = 1
const XO_LabelOp_noreturn = 2
const XO_LabelOp_results = 3
const XO_BranchInfo = 81
const XO_BranchInfo_profile = 0
const XO_BranchInfo_jumps_when_true = 1
const XO_JumpTable = 82
const XO_JumpTable_label = 0
const XO_JumpTable_targets = 1
const XO_JumpTable_index = 2
const XO_JumpTable_absolute = 3
const XO_IrInstr = 83
const XO_IrInstr_mnemonic = 0
const XO_IrInstr_operands = 1
const XO_IrInstr_line = 2
const XO_IrInstr_source = 3
const XO_IrInstr_branch = 4
const XO_IrInstr_origin = 5
const XO_IrInstr_table = 6
const XO_IrInstr_dispatch = 7
const XO_IrInstr_loop_test = 8
const XO_IrInstr_pos = 9
const XO_IrInstr_atomic = 10
const XO_IrInstr_consume = 11
const XO_IrInstr_section = 12
const XO_IrInstr_dispatch_part = 13
const XO_IrInstr_tail = 14
const XO_IrInstr_args = 15
const XO_IrInstr_copy = 16
const XO_IrInstr_rc = 17
const XO_IrInstr_reads = 18
const XO_IrLabel = 84
const XO_IrLabel_name = 0
const XO_IrLoop = 85
const XO_IrLoop_label = 0
const XO_IrLoop_body = 1
const XO_IrLoop_expects = 2
const XO_IrLoop_line = 3
const XO_IrLoop_role = 4
const XO_IrLoop_elements = 5
const XO_StackSlot = 86
const XO_StackSlot_name = 0
const XO_StackSlot_disp = 1
const XO_StackSlot_size = 2
const XO_StackSlot_kind = 3
const XO_StackSlot_type = 4
const XO_Frame = 87
const XO_Frame_saved = 0
const XO_Frame_frame = 1
const XO_Frame_slots = 2
const XO_Frame_dynamic = 3
const XO_IrFunction = 88
const XO_IrFunction_name = 0
const XO_IrFunction_line = 1
const XO_IrFunction_params = 2
const XO_IrFunction_stack_args = 3
const XO_IrFunction_ret = 4
const XO_IrFunction_stack = 5
const XO_IrFunction_body = 6
const XO_IrFunction_tables = 7
const XO_IrFunction_loop_align = 8
const XO_IrFunction_cold = 9
const XO_IrFunction_stack_arrays = 10
const XO_IrFunction_module = 11
const XO_IrFunction_instance = 12
const XO_IrFunction_vs_c = 13
const XO_IrFunction_scaling = 14
const XO_IrFunction_scaled = 15
const XO_IrFunction_scopes = 16
const XO_IrFunction_memory = 17
const XO_IrFunction_same_as = 18
const XO_IrFunction_core = 19
const XO_IrFunction_data = 20
const XO_IrFunction_contents = 21
const XO_IrFunction_elems = 22
const XO_IrFunction_pointees = 23
const XO_IrFunction_entry_regs = 24
const XO_IrFunction_aligns = 25
const XO_IrFunction_source = 26
const XO_IrFunction_variables = 27
const XO_IrFunction_names = 28
const XO_IrFunction_unsafe_blocks = 29
const XO_IrFunction_unsafe = 30
const XO_IrFunction_trusted = 31
const XO_IrFunction_borrows = 32
const XO_IrFunction_fused = 33
const XO_IrFunction_allocated = 34
const XO_IrFunction_frame_arrays = 35
const XO_IrFunction_spans = 36
const XO_IrFunction_segments = 37
const XO_Layout = 89
const XO_Layout_name = 0
const XO_Layout_size = 1
const XO_Layout_align = 2
const XO_Layout_fields = 3
const XO_Program = 90
const XO_Program_functions = 0
const XO_Program_globals = 1
const XO_Program_externs = 2
const XO_Program_target = 3
const XO_Program_applied = 4
const XO_Program_structs = 5
const XO_Diagnostic = 91
const XO_Diagnostic_level = 0
const XO_Diagnostic_line = 1
const XO_Diagnostic_message = 2
const XO_Diagnostic_file = 3

// les enums (leurs valeurs), les alias de types (IrNode, Expr...), puis chaque classe de irload.CLASSES
fn irschema(n: ptr<IrNodes>) {
    xs_module(n, "cpu_lang.ir")
    xs_enum(n, "Level", "[\"erreur\" \"avertissement\"]")
    xs_alias(n, "Expr", "Operand | BinOp | Index | Call | FnCall | Convert | AddrOf | FloatLit | StrLit | Masked | Values | Ref | Chained | Atomic | Range | Closure | Try")
    xs_alias(n, "Operand", "Name | Imm | Mem")
    xs_alias(n, "CondExpr", "Cond | BoolOp | Not")
    xs_alias(n, "Stmt", "VarDecl | Instr | Assign | Label | Loop | If | ComptimeFor | ComptimeLet | Reduction | ForEach | CallStmt | Return | While | For | Break | Continue | Yield | Await | GenFor | Assert | Match | Goto | LabelTable | Vectorized | OverflowMode | OptMode | BoundsMode | Defer | Scope | SStack | Spawn")
    xs_alias(n, "IrOperand", "RegOp | MemOp | ImmOp | LabelOp")
    xs_alias(n, "IrNode", "IrInstr | IrLoop | IrLabel")
    xs_module(n, "cpu_lang.syntax")
    xs_class(n, "Name")
    xs_field(n, "ident", "str", "")
    xs_class(n, "Imm")
    xs_field(n, "value", "int", "")
    xs_class(n, "MemTerm")
    xs_field(n, "name", "str | nil", "")
    xs_field(n, "scale", "int", "1")
    xs_field(n, "disp", "int", "0")
    xs_class(n, "Mem")
    xs_field(n, "terms", "tuple[MemTerm, ...]", "")
    xs_field(n, "size", "str | nil", "nil")
    xs_field(n, "symbol", "str | nil", "nil")
    xs_class(n, "Index")
    xs_field(n, "base", "str", "")
    xs_field(n, "index", "Expr", "")
    xs_field(n, "field", "str | nil", "nil")
    xs_class(n, "Call")
    xs_field(n, "fn", "str", "")
    xs_field(n, "arg", "Expr", "")
    xs_class(n, "Atomic")
    xs_field(n, "fn", "str", "")
    xs_field(n, "args", "tuple[Expr, ...]", "")
    xs_field(n, "order", "str", "\"seq_cst\"")
    xs_field(n, "role", "str", "\"\"")
    xs_class(n, "BinOp")
    xs_field(n, "op", "str", "")
    xs_field(n, "lhs", "Expr", "")
    xs_field(n, "rhs", "Expr", "")
    xs_class(n, "FnCall")
    xs_field(n, "fn", "str", "")
    xs_field(n, "args", "tuple[Expr, ...]", "")
    xs_field(n, "via", "str | nil", "nil")
    xs_field(n, "mode", "str | nil", "nil")
    xs_class(n, "Try")
    xs_field(n, "call", "FnCall", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "profile", "BranchProfile | nil", "nil")
    xs_class(n, "Closure")
    xs_field(n, "params", "tuple[str, ...]", "")
    xs_field(n, "body", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "captures", "tuple[str, ...]", "[]")
    xs_class(n, "Convert")
    xs_field(n, "kind", "str", "")
    xs_field(n, "arg", "Expr", "")
    xs_field(n, "at", "any", "nil")
    xs_class(n, "AddrOf")
    xs_field(n, "symbol", "str", "")
    xs_field(n, "tls", "bool", "0")
    xs_class(n, "FloatLit")
    xs_field(n, "value", "float", "")
    xs_field(n, "kind", "str | nil", "nil")
    xs_class(n, "StrLit")
    xs_field(n, "text", "str", "")
    xs_class(n, "Masked")
    xs_field(n, "value", "Index | Mem | Chained", "")
    xs_field(n, "mask", "str", "")
    xs_class(n, "Values")
    xs_field(n, "items", "tuple[Expr, ...]", "")
    xs_class(n, "Ref")
    xs_field(n, "target", "Expr", "")
    xs_class(n, "Chained")
    xs_field(n, "inner", "Expr", "")
    xs_field(n, "index", "Expr", "")
    xs_field(n, "field", "str | nil", "nil")
    xs_class(n, "Range")
    xs_field(n, "base", "str", "")
    xs_field(n, "lo", "Expr | nil", "")
    xs_field(n, "hi", "Expr | nil", "")
    xs_class(n, "Assign")
    xs_field(n, "target", "Name | Mem | Index | Masked | Values | Chained", "")
    xs_field(n, "op", "str", "")
    xs_field(n, "value", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Instr")
    xs_field(n, "mnemonic", "str", "")
    xs_field(n, "operands", "tuple[Operand, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "profile", "BranchProfile | nil", "nil")
    xs_field(n, "mode", "str | nil", "nil")
    xs_class(n, "VarDecl")
    xs_field(n, "name", "str", "")
    xs_field(n, "kind", "str", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "pin", "str | nil", "nil")
    xs_field(n, "init", "Expr | nil", "nil")
    xs_field(n, "by_value", "bool", "0")
    xs_field(n, "where", "tuple[Cond, ...]", "[]")
    xs_class(n, "Expect")
    xs_field(n, "metric", "str", "")
    xs_field(n, "op", "str", "")
    xs_field(n, "value", "float", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "word", "str", "\"\"")
    xs_field(n, "uarch", "str", "\"\"")
    xs_field(n, "arg", "str", "\"\"")
    xs_field(n, "at", "int", "0")
    xs_field(n, "per", "str", "\"\"")
    xs_class(n, "Cond")
    xs_field(n, "lhs", "Expr", "")
    xs_field(n, "op", "str", "")
    xs_field(n, "rhs", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "signed", "bool", "0")
    xs_class(n, "BoolOp")
    xs_field(n, "op", "str", "")
    xs_field(n, "lhs", "CondExpr", "")
    xs_field(n, "rhs", "CondExpr", "")
    xs_class(n, "Not")
    xs_field(n, "cond", "CondExpr", "")
    xs_class(n, "Bind")
    xs_field(n, "name", "str", "")
    xs_field(n, "call", "FnCall", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Loop")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "cond", "CondExpr", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "role", "str", "\"\"")
    xs_field(n, "elements", "int", "0")
    xs_field(n, "latch", "tuple[Stmt, ...]", "[]")
    xs_field(n, "threaded", "bool", "0")
    xs_class(n, "Vectorized")
    xs_field(n, "x86", "tuple[Stmt, ...]", "")
    xs_field(n, "neon", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "While")
    xs_field(n, "cond", "CondExpr", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "vectorize", "bool", "0")
    xs_field(n, "threaded", "bool", "0")
    xs_field(n, "unroll", "int", "1")
    xs_class(n, "For")
    xs_field(n, "init", "Stmt", "")
    xs_field(n, "cond", "CondExpr", "")
    xs_field(n, "step", "Stmt", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Await")
    xs_field(n, "call", "FnCall | nil", "")
    xs_field(n, "cond", "CondExpr | nil", "")
    xs_field(n, "into", "str | nil", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Yield")
    xs_field(n, "value", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "GenFor")
    xs_field(n, "var", "str", "")
    xs_field(n, "call", "FnCall", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Break")
    xs_field(n, "line", "int", "")
    xs_class(n, "Continue")
    xs_field(n, "line", "int", "")
    xs_class(n, "BranchProfile")
    xs_field(n, "taken", "float | nil", "nil")
    xs_field(n, "pattern", "str | nil", "nil")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "bounds", "bool", "0")
    xs_field(n, "measured", "bool", "0")
    xs_class(n, "Label")
    xs_field(n, "name", "str", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "BoundsMode")
    xs_field(n, "mode", "str", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "OptPass")
    xs_field(n, "name", "str", "")
    xs_field(n, "args", "tuple[Name | OptPass, ...]", "[]")
    xs_field(n, "limits", "tuple[tuple[str, str, int], ...]", "[]")
    xs_field(n, "contracts", "tuple[Expect, ...]", "[]")
    xs_field(n, "made", "str", "\"\"")
    xs_class(n, "Limit")
    xs_field(n, "name", "str", "")
    xs_field(n, "op", "str", "")
    xs_field(n, "value", "int", "")
    xs_field(n, "relative", "bool", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "OptMode")
    xs_field(n, "passes", "tuple[OptPass, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "OverflowMode")
    xs_field(n, "mode", "str", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Goto")
    xs_field(n, "value", "Expr", "")
    xs_field(n, "labels", "tuple[str, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "table", "str | nil", "nil")
    xs_field(n, "base", "str | nil", "nil")
    xs_field(n, "default", "str | nil", "nil")
    xs_class(n, "LabelTable")
    xs_field(n, "name", "str", "")
    xs_field(n, "labels", "tuple[str, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "default", "str | nil", "nil")
    xs_class(n, "If")
    xs_field(n, "cond", "CondExpr", "")
    xs_field(n, "then", "tuple[Stmt, ...]", "")
    xs_field(n, "orelse", "tuple[Stmt, ...]", "")
    xs_field(n, "profile", "BranchProfile | nil", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "cold", "bool", "0")
    xs_field(n, "comptime", "bool", "0")
    xs_field(n, "refusal", "str | nil", "nil")
    xs_field(n, "block", "bool", "0")
    xs_class(n, "Arm")
    xs_field(n, "values", "tuple[Expr, ...]", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "runs", "float | nil", "nil")
    xs_field(n, "cold", "bool", "0")
    xs_class(n, "Match")
    xs_field(n, "value", "Expr", "")
    xs_field(n, "arms", "tuple[Arm, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "enum", "str | nil", "nil")
    xs_field(n, "total", "int", "0")
    xs_field(n, "missing", "tuple[str, ...]", "[]")
    xs_field(n, "misuse", "tuple[tuple[int, str], ...]", "[]")
    xs_field(n, "lower", "str | nil", "nil")
    xs_field(n, "assume", "bool", "0")
    xs_class(n, "Distribution")
    xs_field(n, "kind", "str", "")
    xs_field(n, "args", "tuple[int, ...]", "")
    xs_field(n, "symbol", "str | nil", "nil")
    xs_class(n, "ComptimeFor")
    xs_field(n, "var", "str", "")
    xs_field(n, "lo", "Expr", "")
    xs_field(n, "hi", "Expr", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "step", "Expr", "(Imm 1)")
    xs_field(n, "others", "tuple[str, ...]", "[]")
    xs_field(n, "items", "tuple[tuple[Expr, ...], ...]", "[]")
    xs_field(n, "of", "str | nil", "nil")
    xs_class(n, "ComptimeLet")
    xs_field(n, "name", "str", "")
    xs_field(n, "value", "int | str | Expr", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "kind", "str | nil", "nil")
    xs_class(n, "Iter")
    xs_field(n, "kind", "str", "")
    xs_field(n, "seqs", "tuple[str, ...]", "")
    xs_field(n, "binds", "tuple[tuple[str, bool], ...]", "")
    xs_field(n, "when", "BinOp | nil", "nil")
    xs_field(n, "k", "int", "0")
    xs_class(n, "Reduction")
    xs_field(n, "target", "str", "")
    xs_field(n, "var", "str", "")
    xs_field(n, "lo", "Operand", "")
    xs_field(n, "hi", "Operand", "")
    xs_field(n, "options", "tuple[tuple[str, int | str], ...]", "")
    xs_field(n, "body", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "kind", "str", "\"sum\"")
    xs_field(n, "source", "Iter | nil", "nil")
    xs_class(n, "ForEach")
    xs_field(n, "var", "str", "")
    xs_field(n, "lo", "Operand", "")
    xs_field(n, "hi", "Operand", "")
    xs_field(n, "options", "tuple[tuple[str, int | str], ...]", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "source", "Iter | nil", "nil")
    xs_field(n, "may_be_empty", "bool", "0")
    xs_class(n, "CallStmt")
    xs_field(n, "call", "FnCall", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Return")
    xs_field(n, "value", "Expr | nil", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Scope")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "end", "int", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_class(n, "SStack")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "end", "int", "")
    xs_class(n, "Spawn")
    xs_field(n, "call", "FnCall", "")
    xs_field(n, "options", "tuple[tuple[str, Expr], ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Parallel")
    xs_field(n, "options", "tuple[tuple[str, Expr], ...]", "")
    xs_field(n, "loop", "For | ForEach", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "SpawnSite")
    xs_field(n, "line", "int", "")
    xs_field(n, "function", "str", "")
    xs_field(n, "stack", "Expr", "")
    xs_field(n, "source", "str | nil", "nil")
    xs_field(n, "pin", "str | nil", "nil")
    xs_field(n, "caller", "str | nil", "nil")
    xs_class(n, "Defer")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Assert")
    xs_field(n, "value", "Expr", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Param")
    xs_field(n, "name", "str", "")
    xs_field(n, "kind", "str", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "pin", "str | nil", "nil")
    xs_field(n, "align", "int | nil", "nil")
    xs_field(n, "noalias", "bool", "0")
    xs_field(n, "copy", "bool", "0")
    xs_field(n, "check", "bool", "0")
    xs_field(n, "layout", "str | nil", "nil")
    xs_field(n, "generic", "bool", "0")
    xs_field(n, "mut", "bool", "0")
    xs_field(n, "length", "str | nil", "nil")
    xs_field(n, "where", "tuple[Cond, ...]", "[]")
    xs_class(n, "Function")
    xs_field(n, "name", "str", "")
    xs_field(n, "params", "tuple[Param, ...]", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "data", "tuple[tuple[str, int], ...]", "[]")
    xs_field(n, "contents", "tuple[tuple[str, Distribution], ...]", "[]")
    xs_field(n, "ret", "str | nil", "nil")
    xs_field(n, "extern", "bool", "0")
    xs_field(n, "variadic", "bool", "0")
    xs_field(n, "module", "str | nil", "nil")
    xs_field(n, "source", "str | nil", "nil")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "hot", "tuple[str, ...]", "[]")
    xs_field(n, "only", "tuple[str, ...]", "[]")
    xs_field(n, "scaled", "tuple[str, tuple[int, ...]] | nil", "nil")
    xs_field(n, "scopes", "tuple[tuple[int, Expect], ...]", "[]")
    xs_field(n, "inline", "bool", "0")
    xs_field(n, "align_loops", "int | nil", "nil")
    xs_field(n, "same_as", "str | nil", "nil")
    xs_field(n, "sites", "tuple[tuple[int, str, str], ...]", "[]")
    xs_field(n, "ret_where", "tuple[Cond, ...]", "[]")
    xs_field(n, "ret_name", "str | nil", "nil")
    xs_field(n, "ranges", "tuple[tuple[str, int, int], ...]", "[]")
    xs_field(n, "instance", "str | nil", "nil")
    xs_field(n, "closure", "bool", "0")
    xs_field(n, "fused", "tuple[str, ...]", "[]")
    xs_field(n, "generator", "bool", "0")
    xs_field(n, "asynchronous", "bool", "0")
    xs_field(n, "comptime", "bool", "0")
    xs_field(n, "entry", "bool", "0")
    xs_field(n, "base_only", "bool", "0")
    xs_field(n, "own", "bool", "0")
    xs_field(n, "counts", "tuple[float, ...]", "[]")
    xs_field(n, "unsafe", "bool", "0")
    xs_field(n, "trusted", "str | nil", "nil")
    xs_field(n, "unsafe_blocks", "tuple[tuple[int, int], ...]", "[]")
    xs_field(n, "raw", "tuple[tuple[int, str, bool], ...]", "[]")
    xs_field(n, "safety", "bool", "0")
    xs_class(n, "Schedule")
    xs_field(n, "name", "str", "")
    xs_field(n, "function", "str", "")
    xs_field(n, "args", "tuple[tuple[str, int | str | float], ...]", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "only", "tuple[str, ...]", "[]")
    xs_field(n, "module", "str | nil", "nil")
    xs_class(n, "Test")
    xs_field(n, "name", "str", "")
    xs_field(n, "body", "tuple[Stmt, ...]", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Global")
    xs_field(n, "name", "str", "")
    xs_field(n, "kind", "str", "")
    xs_field(n, "count", "int | nil", "")
    xs_field(n, "values", "tuple[int | float, ...]", "")
    xs_field(n, "const", "bool", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "text", "str | nil", "nil")
    xs_field(n, "size", "str | nil", "nil")
    xs_field(n, "align", "int | nil", "nil")
    xs_field(n, "module", "str | nil", "nil")
    xs_field(n, "tls", "bool", "0")
    xs_field(n, "guarded_by", "str | nil", "nil")
    xs_field(n, "sharing", "str", "\"local\"")
    xs_class(n, "Struct")
    xs_field(n, "name", "str", "")
    xs_field(n, "fields", "tuple[tuple[str, str], ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "[]")
    xs_field(n, "union", "bool", "0")
    xs_field(n, "params", "tuple[str, ...]", "[]")
    xs_field(n, "numbers", "tuple[tuple[str, str], ...]", "[]")
    xs_field(n, "instance", "str | nil", "nil")
    xs_field(n, "frame", "tuple[str, tuple[tuple[str, str], ...]] | nil", "nil")
    xs_field(n, "niche", "tuple[str, int] | nil", "nil")
    xs_class(n, "Distinct")
    xs_field(n, "name", "str", "")
    xs_field(n, "base", "str", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Enum")
    xs_field(n, "name", "str", "")
    xs_field(n, "base", "str", "")
    xs_field(n, "variants", "tuple[tuple[str, int], ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "prefix", "str", "\"\"")
    xs_field(n, "shown", "str", "\"\"")
    xs_class(n, "Method")
    xs_field(n, "name", "str", "")
    xs_field(n, "params", "tuple[Param, ...]", "")
    xs_field(n, "ret", "str | nil", "")
    xs_field(n, "line", "int", "")
    xs_class(n, "Interface")
    xs_field(n, "name", "str", "")
    xs_field(n, "methods", "tuple[Method, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "params", "tuple[str, ...]", "[]")
    xs_class(n, "Impl")
    xs_field(n, "interface", "str", "")
    xs_field(n, "type", "str", "")
    xs_field(n, "functions", "tuple[Function, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "params", "tuple[Param, ...]", "[]")
    xs_class(n, "Applied")
    xs_field(n, "function", "str", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "what", "str", "")
    xs_field(n, "done", "bool", "")
    xs_field(n, "effect", "str", "")
    xs_field(n, "after", "tuple[Stmt, ...]", "")
    xs_field(n, "cost", "tuple[float, float] | nil", "nil")
    xs_field(n, "proof", "str", "\"\"")
    xs_field(n, "seconds", "float", "\"0.0\"")
    xs_class(n, "Module")
    xs_field(n, "functions", "list[Function]", "[]")
    xs_field(n, "schedules", "list[Schedule]", "[]")
    xs_field(n, "target", "str | nil", "nil")
    xs_field(n, "uarch", "str | nil", "nil")
    xs_field(n, "globals", "list[Global]", "[]")
    xs_field(n, "structs", "list[Struct]", "[]")
    xs_field(n, "enums", "list[Enum]", "[]")
    xs_field(n, "externs", "list[Function]", "[]")
    xs_field(n, "imports", "list[tuple[str, int, str | nil]]", "[]")
    xs_field(n, "tests", "list[Test]", "[]")
    xs_field(n, "distincts", "list[Distinct]", "[]")
    xs_field(n, "interfaces", "list[Interface]", "[]")
    xs_field(n, "impls", "list[Impl]", "[]")
    xs_field(n, "generic_uses", "list[tuple[str, int]]", "[]")
    xs_field(n, "budget", "tuple[Limit, ...]", "[]")
    xs_field(n, "applied", "tuple[Applied, ...]", "[]")
    xs_field(n, "spawns", "tuple[SpawnSite, ...]", "[]")
    xs_field(n, "path", "str | nil", "nil")
    xs_module(n, "cpu_lang.ir")
    xs_class(n, "RegOp")
    xs_field(n, "name", "str", "")
    xs_class(n, "MemOp")
    xs_field(n, "base", "str | nil", "")
    xs_field(n, "index", "str | nil", "")
    xs_field(n, "scale", "int", "1")
    xs_field(n, "disp", "int", "0")
    xs_field(n, "size", "str | nil", "nil")
    xs_field(n, "symbol", "str | nil", "nil")
    xs_field(n, "segment", "str | nil", "nil")
    xs_class(n, "ImmOp")
    xs_field(n, "value", "int", "")
    xs_class(n, "LabelOp")
    xs_field(n, "label", "str", "")
    xs_field(n, "extern", "bool", "0")
    xs_field(n, "noreturn", "bool", "0")
    xs_field(n, "results", "tuple[str, ...]", "[]")
    xs_class(n, "BranchInfo")
    xs_field(n, "profile", "BranchProfile | nil", "")
    xs_field(n, "jumps_when_true", "bool", "")
    xs_class(n, "JumpTable")
    xs_field(n, "label", "str", "")
    xs_field(n, "targets", "tuple[str, ...]", "")
    xs_field(n, "index", "str", "")
    xs_field(n, "absolute", "bool", "0")
    xs_class(n, "IrInstr")
    xs_field(n, "mnemonic", "str", "")
    xs_field(n, "operands", "tuple[IrOperand, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "source", "str", "")
    xs_field(n, "branch", "BranchInfo | nil", "nil")
    xs_field(n, "origin", "str | nil", "nil")
    xs_field(n, "table", "JumpTable | nil", "nil")
    xs_field(n, "dispatch", "bool", "0")
    xs_field(n, "loop_test", "bool", "0")
    xs_field(n, "pos", "int | nil", "nil")
    xs_field(n, "atomic", "bool", "0")
    xs_field(n, "consume", "bool", "0")
    xs_field(n, "section", "str", "\"\"")
    xs_field(n, "dispatch_part", "bool", "0")
    xs_field(n, "tail", "bool", "0")
    xs_field(n, "args", "tuple[str, ...]", "[]")
    xs_field(n, "copy", "int", "0")
    xs_field(n, "rc", "bool", "0")
    xs_field(n, "reads", "tuple[str, ...]", "[]")
    xs_class(n, "IrLabel")
    xs_field(n, "name", "str", "")
    xs_class(n, "IrLoop")
    xs_field(n, "label", "str", "")
    xs_field(n, "body", "list[IrNode]", "")
    xs_field(n, "expects", "tuple[Expect, ...]", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "role", "str", "\"\"")
    xs_field(n, "elements", "int", "0")
    xs_class(n, "StackSlot")
    xs_field(n, "name", "str", "")
    xs_field(n, "disp", "int", "")
    xs_field(n, "size", "int", "")
    xs_field(n, "kind", "str", "")
    xs_field(n, "type", "str", "")
    xs_class(n, "Frame")
    xs_field(n, "saved", "list[str]", "")
    xs_field(n, "frame", "int", "")
    xs_field(n, "slots", "list[StackSlot]", "")
    xs_field(n, "dynamic", "int", "0")
    xs_class(n, "IrFunction")
    xs_required(n, "name body line")
    xs_field(n, "name", "str", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "params", "dict[str, str]", "[]")
    xs_field(n, "stack_args", "dict[str, int]", "[]")
    xs_field(n, "ret", "str | nil", "nil")
    xs_field(n, "stack", "Frame | nil", "nil")
    xs_field(n, "body", "list[IrNode]", "")
    xs_field(n, "tables", "list[JumpTable]", "[]")
    xs_field(n, "loop_align", "int", "16")
    xs_field(n, "cold", "list[tuple[str, str]]", "[]")
    xs_field(n, "stack_arrays", "int", "0")
    xs_field(n, "module", "str | nil", "nil")
    xs_field(n, "instance", "str | nil", "nil")
    xs_named(n)
    xs_version(n, 2)
    xs_field(n, "vs_c", "tuple[Expect, ...]", "[]")
    xs_field(n, "scaling", "tuple[Expect, ...]", "[]")
    xs_field(n, "scaled", "tuple[str, tuple[int, ...]] | nil", "nil")
    xs_field(n, "scopes", "tuple[tuple[int, Expect], ...]", "[]")
    xs_field(n, "memory", "tuple[Expect, ...]", "[]")
    xs_field(n, "same_as", "str | nil", "nil")
    xs_field(n, "core", "str | nil", "nil")
    xs_field(n, "data", "dict[str, int]", "[]")
    xs_field(n, "contents", "dict[str, Distribution]", "[]")
    xs_field(n, "elems", "dict[str, int]", "[]")
    xs_field(n, "pointees", "dict[str, str]", "[]")
    xs_field(n, "entry_regs", "dict[str, str]", "[]")
    xs_field(n, "aligns", "dict[str, tuple[str, int, int]]", "[]")
    xs_version(n, 3)
    xs_field(n, "source", "str | nil", "nil")
    xs_field(n, "variables", "list[tuple[str, str, int, bool]]", "[]")
    xs_field(n, "names", "dict[str, str]", "[]")
    xs_version(n, 4)
    xs_field(n, "unsafe_blocks", "tuple[tuple[int, int], ...]", "[]")
    xs_field(n, "unsafe", "bool", "0")
    xs_field(n, "trusted", "str | nil", "nil")
    xs_field(n, "borrows", "tuple[str, ...]", "[]")
    xs_version(n, 5)
    xs_field(n, "fused", "tuple[str, ...]", "[]")
    xs_version(n, 6)
    xs_field(n, "allocated", "dict[str, str]", "[]")
    xs_field(n, "frame_arrays", "tuple[range, ...]", "[]")
    xs_version(n, 8)
    xs_field(n, "spans", "dict[str, tuple[int, int]] | nil", "nil")
    xs_field(n, "segments", "dict[str, tuple[tuple[int, int], ...]] | nil", "nil")
    xs_class(n, "Layout")
    xs_field(n, "name", "str", "")
    xs_field(n, "size", "int", "")
    xs_field(n, "align", "int", "")
    xs_field(n, "fields", "tuple[tuple[str, str, int], ...]", "[]")
    xs_class(n, "Program")
    xs_field(n, "functions", "list[IrFunction]", "")
    xs_field(n, "globals", "list[Global]", "[]")
    xs_field(n, "externs", "list[str]", "[]")
    xs_field(n, "target", "str", "\"x86_64\"")
    xs_field(n, "applied", "tuple[Applied, ...]", "[]")
    xs_field(n, "structs", "tuple[Layout, ...]", "[]")
    xs_class(n, "Diagnostic")
    xs_field(n, "level", "Level", "")
    xs_field(n, "line", "int", "")
    xs_field(n, "message", "str", "")
    xs_field(n, "file", "str | nil", "nil")
}
