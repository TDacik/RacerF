(* Utilities for manipulation with Frama-C's memory zones.
 *
 * The main goal is checking of atomicity of memory accesses
 * which cannot be done purely on memory bases.
 *
 * Author: Tomas Dacik (idacik@fit.vut.cz), 2026 *)

open Cil_types

let is_atomic_type typ = Ast_types.has_attribute Constants.racerf_atomic_attr typ

let is_fully_atomic_type typ =
  if Ast_types.is_array typ 
  then is_atomic_type @@ Ast_types.element_type typ
  else is_atomic_type typ

let concretise_zone_aux fn zone =
  try Memory_zone.fold_i (fun base offsets acc ->
    if Int_Intervals.is_top offsets then acc
    else match fn (base, offsets) with
      | Some x -> x :: acc
      | None -> acc
  ) zone []
  with Abstract_interp.Error_Top -> []

let rec filter_offsets base typ offsets =
  match typ.tnode with
  | TComp { cstruct = true; cfields = Some fields; _ } ->
    List.fold_left (remove_atomic_fields base) offsets fields
  | TComp _ -> (
    Imprecision.add (Imprecision.AtomicAttr base);
    offsets)
  | _ -> offsets

and remove_atomic_fields base offsets field =
  if is_fully_atomic_type field.ftype
  then
    let offset, size = Cil.fieldBitsOffset field in
    let field_interval = Int_Intervals.inject_bounds (Z.of_int offset) (Z.of_int size) in
    let _ = Format.printf "Whole %a" Int_Intervals.pretty offsets in
    let _ = Format.printf "Removing %a in base %a" Int_Intervals.pretty field_interval  Base.pretty base in
    Int_Intervals.diff offsets field_interval
  else if Ast_types.has_attribute_memory_block Constants.racerf_atomic_attr field.ftype
  then filter_offsets base field.ftype offsets
  else offsets

let filter_atomic (base, offsets) = match Base.typeof base with
  | Some t when is_fully_atomic_type t -> None
  | Some t when Ast_types.has_attribute_memory_block "racerf_atomic" t ->
    Some (base, filter_offsets base t offsets) 
  | _ -> Some (base, offsets)

let concretise_zone = concretise_zone_aux filter_atomic

